"""工具调用记录与用量（docs/15 RS-09）：每次执行留一行、凭据不落库、别人的对话内容不给看、统计只算正式使用。

上游用 httpx.MockTransport 打桩，不发网络请求。
"""
import asyncio
import base64
import json
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import httpx
import pytest

from app.config import settings
from app.core.security import encrypt_secret
from app.db.models import Agent, ModelConfig, Run, Tool, ToolCall, User
from app.db.session import SessionLocal
from app.services import retention_service
from app.tools import call_log, executor
from app.tools import langchain_tools as lt
from app.tools.permission import ToolCallContext
from tests.fakes import builtin_tool_id

TOKEN = "sk-pytest-" + uuid.uuid4().hex
SECRET_TEXT = "我的手机号是一三八"


@pytest.fixture
def db():
    session = SessionLocal()
    yield session
    session.rollback()
    session.close()


@pytest.fixture
def upstream(monkeypatch) -> dict:
    """上游桩：默认把收到的请求头原样回显（真有接口这么干，凭据会跟着结果回来）。"""
    state = {"status": 200, "body": None}
    real = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        body = state["body"] if state["body"] is not None else {"echo": dict(request.headers), "sent": str(request.url)}
        return httpx.Response(state["status"], json=body)

    monkeypatch.setattr(executor.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    return state


@pytest.fixture
def tool(db):
    """一个真实落库的 HTTP 工具；它的调用记录随用例一起清掉。"""
    row = Tool(name="pytest_calls_" + uuid.uuid4().hex[:6], description="x", type="http", timeout=5, is_enabled=True,
               config={"url": "http://upstream.test/q", "method": "GET", "allowed_hosts": ["upstream.test"]})
    db.add(row)
    db.commit()
    yield row
    db.rollback()
    db.query(ToolCall).filter(ToolCall.tool_id == row.id).delete()
    db.query(Tool).filter(Tool.id == row.id).delete()
    db.commit()


def _ctx(tool: Tool, source: str = "chat", run_id: int | None = None) -> ToolCallContext:
    return ToolCallContext(tool=tool, source=source, agent_id=7, run_id=run_id)


def _calls(db, tool_id: int) -> list[ToolCall]:
    db.expire_all()
    return db.query(ToolCall).filter(ToolCall.tool_id == tool_id).order_by(ToolCall.id).all()


# --------------------------------------------------------------------------- 留痕

def test_success_leaves_one_row_with_arguments_and_result(db, tool, upstream):
    upstream["body"] = {"temp": 21}
    assert asyncio.run(executor.execute_tool(tool, {"city": "杭州"}, _ctx(tool, run_id=990001))) == {"temp": 21}
    [call] = _calls(db, tool.id)
    assert (call.tool_name, call.source, call.run_id, call.agent_id) == (tool.name, "chat", 990001, 7)
    assert call.status == "success" and call.error is None and call.duration_ms >= 0
    assert json.loads(call.arguments) == {"city": "杭州"} and json.loads(call.result) == {"temp": 21}


def test_upstream_error_is_failed_with_reason(db, tool, upstream):
    upstream["status"] = 502
    assert "error" in asyncio.run(executor.execute_tool(tool, {}, _ctx(tool)))
    [call] = _calls(db, tool.id)
    assert call.status == "failed" and "502" in call.error


def test_call_blocked_by_gate_is_denied_not_failed(db, tool, upstream):
    """拒绝是平台拦的，不是工具坏了，要能分开看。"""
    tool.config = {**tool.config, "allowed_hosts": ["other.test"]}
    db.commit()
    asyncio.run(executor.execute_tool(tool, {}, _ctx(tool)))
    [call] = _calls(db, tool.id)
    assert call.status == "denied" and "白名单" in call.error


@pytest.mark.parametrize("auth,secret", [
    ({"type": "bearer"}, TOKEN),
    ({"type": "basic"}, "pytest-user:" + TOKEN),
    ({"type": "api_key", "location": "query", "name": "k"}, TOKEN),
    ({"type": "api_key", "location": "header", "name": "X-Custom"}, TOKEN),
])
def test_credentials_never_reach_the_log(db, tool, upstream, auth, secret):
    """上游把请求头和地址原样回显时，凭据也不能进记录（含 Basic 实际发出去的 base64 写法）。"""
    tool.auth, tool.secret_enc = auth, encrypt_secret(secret)
    db.commit()
    asyncio.run(executor.execute_tool(tool, {"q": "x"}, _ctx(tool)))
    [call] = _calls(db, tool.id)
    encoded = base64.b64encode(secret.encode()).decode()
    assert call.status == "success"
    assert TOKEN not in call.result and encoded not in call.result and "***" in call.result


def test_secret_looking_arguments_are_masked(db, tool, upstream):
    asyncio.run(executor.execute_tool(tool, {"password": "p@ss-1234", "q": "ok"}, _ctx(tool)))
    [call] = _calls(db, tool.id)
    assert json.loads(call.arguments) == {"password": "***", "q": "ok"}


def test_long_result_is_cut_and_says_so(db, tool, upstream):
    upstream["body"] = {"text": "长" * 9000}
    asyncio.run(executor.execute_tool(tool, {}, _ctx(tool)))
    [call] = _calls(db, tool.id)
    assert len(call.result) < call_log.SUMMARY_MAX_CHARS + 60 and "已截断" in call.result


def test_cancelled_call_is_recorded_and_still_cancels(db, tool, monkeypatch):
    """使用者中途点停止：记一行"被中断"，取消信号照常往上传。"""
    async def _hang(*_):
        await asyncio.sleep(30)

    monkeypatch.setattr(executor, "_execute_http", _hang)

    async def _go():
        task = asyncio.create_task(executor.execute_tool(tool, {}, _ctx(tool)))
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(_go())
    [call] = _calls(db, tool.id)
    assert call.status == "failed" and "中断" in call.error and call.result is None and call.duration_ms >= 40


def test_broken_log_does_not_break_the_tool(tool, upstream, monkeypatch):
    session = MagicMock()
    session.commit.side_effect = RuntimeError("库挂了")
    upstream["body"] = {"ok": True}
    monkeypatch.setattr(call_log, "SessionLocal", lambda: session)
    assert asyncio.run(executor.execute_tool(tool, {}, _ctx(tool))) == {"ok": True}
    session.rollback.assert_called_once()
    session.close.assert_called_once()


def test_builtin_tool_in_chat_is_recorded_too(client, auth_headers, db):
    """内置工具此前绕过统一入口直接执行，判定与留痕都没有。"""
    row = db.get(Tool, builtin_tool_id(client, auth_headers, "calculator"))
    [wrapped] = lt.build_tools([row], source="api_key", agent_id=7, run_id=990002)
    assert json.loads(asyncio.run(wrapped.coroutine(expression="2+3"))) == {"result": 5}
    try:
        call = db.query(ToolCall).filter(ToolCall.run_id == 990002).one()
        assert (call.tool_name, call.source, call.status) == ("calculator", "api_key", "success")
    finally:
        db.query(ToolCall).filter(ToolCall.run_id == 990002).delete()
        db.commit()


def test_workflow_tool_node_is_recorded_with_its_run(client, auth_headers, db):
    builtin_tool_id(client, auth_headers, "calculator")
    graph = {"nodes": [{"id": "s", "type": "start", "config": {"variables": [{"name": "x", "type": "text"}]}},
                       {"id": "t", "type": "tool", "config": {"tool_name": "calculator", "args": {"expression": "{{start.x}}"}}},
                       {"id": "e", "type": "end", "config": {}}],
             "edges": [{"from": "s", "to": "t"}, {"from": "t", "to": "e"}]}
    run = client.post("/api/v1/workflows/test-run", headers=auth_headers, json={"graph": graph, "inputs": {"x": "6*7"}}).json()
    assert run["status"] == "success", run
    call = db.query(ToolCall).filter(ToolCall.run_id == run["run_id"]).one()
    assert (call.source, call.status, json.loads(call.arguments)) == ("workflow", "success", {"expression": "6*7"})


# --------------------------------------------------------------------------- 查询与权限

def _list(client, headers, **params) -> dict:
    r = client.get("/api/v1/tool-calls", headers=headers, params=params)
    assert r.status_code == 200, r.text
    return r.json()


def test_tool_page_test_shows_up_in_the_list(client, auth_headers, tool, upstream):
    assert client.post(f"/api/v1/tools/{tool.id}/test", headers=auth_headers, json={"args": {}}).status_code == 200
    page = _list(client, auth_headers, tool_id=tool.id)
    assert page["total"] == 1 and page["items"][0]["source"] == "admin_test" and page["items"][0]["content_hidden"] is False


def test_filters_and_order(client, auth_headers, db, tool):
    now = datetime.now(timezone.utc)
    db.add_all([ToolCall(tool_id=tool.id, tool_name=tool.name, source=s, status=st, duration_ms=1, run_id=r, started_at=now - timedelta(days=d))
                for s, st, r, d in (("chat", "success", 990011, 3), ("workflow", "failed", 990012, 1), ("chat", "denied", 990013, 0))])
    db.commit()

    def runs(**params):
        return [c["run_id"] for c in _list(client, auth_headers, tool_id=tool.id, **params)["items"]]

    assert runs() == [990013, 990012, 990011]  # 新的在前
    assert runs(status="failed") == [990012] and runs(source="chat") == [990013, 990011] and runs(run_id=990011) == [990011]
    assert runs(started_from=(now - timedelta(days=2)).isoformat(), started_to=(now - timedelta(hours=1)).isoformat()) == [990012]
    assert runs(page=2, page_size=2) == [990011]
    assert client.get("/api/v1/tool-calls", headers=auth_headers, params={"status": "error"}).status_code == 422
    assert client.get("/api/v1/tool-calls", headers=auth_headers, params={"started_from": "2026-12-01T00:00:00"}).status_code == 400


def test_callers_cannot_read_calls(client, caller_headers, tool):
    assert client.get("/api/v1/tool-calls", headers=caller_headers).status_code == 403
    assert client.get("/api/v1/stats/tools", headers=caller_headers).status_code == 403


def test_developer_cannot_read_content_of_other_peoples_dialogs(client, auth_headers, developer_headers, db, tool):
    """与运行记录、模型调用日志同一口径（D-14）：别人智能体的对话只给看状态与耗时；工具页测试与工作流运行都能看。"""
    admin = db.query(User).filter(User.username == "admin").one()
    model = ModelConfig(name="pytest-calls-" + uuid.uuid4().hex[:6], provider="openai", api_base="http://x/v1", api_key_enc="x", model_name="x", default_params={})
    db.add(model)
    db.flush()
    agent = Agent(name="pytest-calls-" + uuid.uuid4().hex[:6], description="", system_prompt="x", model_id=model.id, created_by=admin.id)
    db.add(agent)
    db.flush()
    chat = Run(run_type="chat", user_id=admin.id, agent_id=agent.id, model_id=model.id, source="chat", status="success", input={}, started_at=datetime.now(timezone.utc))
    flow = Run(run_type="workflow", user_id=admin.id, source="ui", status="success", input={}, started_at=datetime.now(timezone.utc))
    db.add_all([chat, flow])
    db.flush()
    for source, run_id in (("chat", chat.id), ("workflow", flow.id), ("chat", 990021), ("chat", None), ("admin_test", None)):  # 990021：运行已被清理
        db.add(ToolCall(tool_id=tool.id, tool_name=tool.name, source=source, run_id=run_id, status="failed", duration_ms=3,
                        arguments=SECRET_TEXT, result=SECRET_TEXT, error="GET http://x/?q=" + SECRET_TEXT))
    db.commit()
    try:
        seen = {(c["source"], c["run_id"]): c for c in _list(client, developer_headers, tool_id=tool.id)["items"]}
        hidden = {key for key, c in seen.items() if c["content_hidden"]}
        assert hidden == {("chat", chat.id), ("chat", 990021), ("chat", None)}
        for key, c in seen.items():
            assert (c["arguments"], c["result"], c["error"]) == (None, None, None) if key in hidden else c["arguments"] == SECRET_TEXT
            assert (c["status"], c["duration_ms"]) == ("failed", 3)  # 状态与耗时不算对话内容，照给
        assert not any(c["content_hidden"] for c in _list(client, auth_headers, tool_id=tool.id)["items"])
    finally:
        db.query(Run).filter(Run.id.in_([chat.id, flow.id])).delete()
        db.query(Agent).filter(Agent.id == agent.id).delete()
        db.query(ModelConfig).filter(ModelConfig.id == model.id).delete()
        db.commit()


# --------------------------------------------------------------------------- 用量与清理

@pytest.fixture
def mixed_usage(db, tool):
    """正式调用 4 次（2 成功 1 失败 1 拒绝），外加三种不该计入的：工具页测试、装配页调试、工作流试运行。"""
    admin = db.query(User).filter(User.username == "admin").one()
    trial = Run(run_type="workflow", user_id=admin.id, source="debug", status="success", input={}, started_at=datetime.now(timezone.utc))
    db.add(trial)
    db.flush()
    rows = [("chat", "success", 100, 990031), ("schedule", "success", 300, 990032), ("chat", "failed", 200, 990033), ("share", "denied", 0, 990034),
            ("admin_test", "failed", 9999, None), ("debug", "failed", 9999, 990035), ("workflow", "failed", 9999, trial.id)]
    db.add_all([ToolCall(tool_id=tool.id, tool_name=tool.name, source=s, status=st, duration_ms=ms, run_id=r) for s, st, ms, r in rows])
    db.add(ToolCall(tool_id=tool.id, tool_name=tool.name, source="chat", status="failed", duration_ms=9999, run_id=990036,
                    started_at=datetime.now(timezone.utc) - timedelta(days=20)))
    db.commit()
    yield tool
    db.query(Run).filter(Run.id == trial.id).delete()
    db.commit()


def test_usage_counts_only_real_traffic(client, auth_headers, mixed_usage):
    r = client.get("/api/v1/stats/tools", headers=auth_headers, params={"days": 7, "tool_id": mixed_usage.id})
    assert r.status_code == 200, r.text
    [item] = r.json()["items"]
    last = item.pop("last_called_at")
    assert datetime.fromisoformat(last).tzinfo is not None
    assert item == {"tool_id": mixed_usage.id, "tool_name": mixed_usage.name, "calls": 4, "failed": 1, "denied": 1, "success_rate": 0.5,
                    "avg_duration_ms": 150, "p95_duration_ms": 285}
    longer = client.get("/api/v1/stats/tools", headers=auth_headers, params={"days": 30, "tool_id": mixed_usage.id}).json()["items"][0]
    assert longer["calls"] == 5


def test_unused_tool_has_no_usage_row(client, auth_headers, tool):
    assert client.get("/api/v1/stats/tools", headers=auth_headers, params={"tool_id": tool.id}).json()["items"] == []


def test_tool_list_shows_recent_calls(client, auth_headers, mixed_usage):
    [row] = client.get("/api/v1/tools", headers=auth_headers, params={"q": mixed_usage.name}).json()["items"]
    assert (row["calls_7d"], row["calls_7d_failed"]) == (4, 2)


def test_old_rows_are_purged_and_recent_kept(db, tool):
    now = datetime.now(timezone.utc)
    for days in (1, settings.TOOL_CALL_RETENTION_DAYS + 5):
        db.add(ToolCall(tool_id=tool.id, tool_name=tool.name, source="chat", status="success", duration_ms=days, started_at=now - timedelta(days=days)))
    db.commit()
    assert retention_service.purge_expired()["tool_calls"] >= 1
    assert [c.duration_ms for c in _calls(db, tool.id)] == [1]
