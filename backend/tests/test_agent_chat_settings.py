"""智能体的对话设置与内置工具按需绑定（docs/15 AG-08，FR-055）。

验收口径：历史条数设几条就带几条原文，0 表示每个问题单独回答，留空跟随全局；工具轮数超过智能体自己的上限即结束、运行记录 failed；
没绑任何工具时发给模型的请求里没有工具声明；越界值 422。模型换成桩，不发网络请求。
"""
import json
import uuid

import pytest
from langchain_core.messages import HumanMessage

from app.config import settings
from app.db.models import AgentVersion, Conversation, Message, Run
from app.db.session import SessionLocal
from app.services import chat_service
from tests.fakes import AnswerModel, ScriptedModel, ToolLoopModel, builtin_tool_id


def _uid() -> str:
    return uuid.uuid4().hex[:6]


@pytest.fixture
def db():
    session = SessionLocal()
    yield session
    session.close()


@pytest.fixture
def make_agent(client, auth_headers):
    """建模型与已发布的智能体；用完按外键方向清掉。"""
    model = client.post("/api/v1/models", headers=auth_headers, json={
        "name": "pytest-cs-model-" + _uid(), "provider": "openai", "api_base": "http://upstream.test/v1", "api_key": "sk-test", "model_name": "x", "default_params": {}}).json()
    made: list[int] = []

    def _make(chat_config: dict | None = None, tool_ids: list[int] | None = None) -> int:
        r = client.post("/api/v1/agents", headers=auth_headers, json={
            "name": "pytest-cs-" + _uid(), "system_prompt": "你是助手", "model_id": model["id"], "tool_ids": tool_ids or [], "chat_config": chat_config or {}})
        assert r.status_code == 200, r.text
        made.append(r.json()["id"])
        assert client.post(f"/api/v1/agents/{made[-1]}/publish", headers=auth_headers).status_code == 200
        return made[-1]

    yield _make
    for aid in made:
        client.delete(f"/api/v1/agents/{aid}", headers=auth_headers)
    client.delete(f"/api/v1/models/{model['id']}", headers=auth_headers)


def _conversation(db, agent_id: int, rounds: int, summary: str | None = None) -> int:
    """agent_id 名下的一个会话：rounds 轮"问i / 答i"，最后一条是这一轮刚落库的问题"现在的问题"。"""
    owner = db.query(Run.user_id).first() or db.execute(__import__("sqlalchemy").text("select id from users order by id limit 1")).first()
    conv = Conversation(kind="agent", agent_id=agent_id, user_id=owner[0], title="pytest-cs", summary=summary)
    db.add(conv)
    db.flush()
    for i in range(1, rounds + 1):
        db.add(Message(conversation_id=conv.id, role="user", content=f"问{i}"))
        db.flush()
        db.add(Message(conversation_id=conv.id, role="assistant", content=f"答{i}"))
        db.flush()
    db.add(Message(conversation_id=conv.id, role="user", content="现在的问题"))
    db.commit()
    return conv.id


def _context(db, agent_id: int, conversation_id: int):
    return chat_service.build_chat_context(db, agent_id, "现在的问题", conversation_id)


def _texts(ctx) -> list[str]:
    return [m.content for m in ctx.history_messages]


@pytest.mark.parametrize("bad", [{"history_messages": -1}, {"history_messages": 51}, {"max_tool_iterations": 0}, {"max_tool_iterations": 11}])
def test_out_of_range_settings_are_rejected(client, auth_headers, make_agent, bad):
    agent = client.get(f"/api/v1/agents/{make_agent()}", headers=auth_headers).json()
    body = {k: agent[k] for k in ("name", "description", "system_prompt", "model_id", "params", "kb_ids", "tool_ids", "skill_ids")}
    r = client.put(f"/api/v1/agents/{agent['id']}", headers=auth_headers, json={**body, "chat_config": bad, "expected_updated_at": agent["updated_at"]})
    assert r.status_code == 422, r.text


@pytest.mark.parametrize("edge", [{"history_messages": 0, "max_tool_iterations": 1}, {"history_messages": 50, "max_tool_iterations": 10}])
def test_boundary_settings_are_saved_and_published(db, make_agent, edge):
    agent_id = make_agent(edge)
    live = db.query(AgentVersion).filter(AgentVersion.agent_id == agent_id).one().snapshot["chat_config"]
    assert {k: live[k] for k in edge} == edge


def test_history_follows_global_when_unset(db, make_agent, monkeypatch):
    monkeypatch.setattr(settings, "CHAT_HISTORY_MAX_MESSAGES", 4)
    agent_id = make_agent()
    # 6 条历史、全局 4 条：更早的 2 条还不够一批，按原文补进去
    assert _texts(_context(db, agent_id, _conversation(db, agent_id, 3))) == ["问1", "答1", "问2", "答2", "问3", "答3", "现在的问题"]


def test_own_history_limit_is_exact(db, make_agent):
    """自己设了 2 条，就只有最近 2 条原文：更早的不再按原文补进去，有摘要时带摘要。"""
    agent_id = make_agent({"history_messages": 2})
    assert _texts(_context(db, agent_id, _conversation(db, agent_id, 3))) == ["问3", "答3", "现在的问题"]
    summary, *rest = _texts(_context(db, agent_id, _conversation(db, agent_id, 3, summary="他买的是 X200")))
    assert "他买的是 X200" in summary and rest == ["问3", "答3", "现在的问题"]


def test_zero_history_answers_each_question_alone(db, make_agent):
    """0 条：连摘要也不带，也不再为它花一次模型调用去生成。"""
    agent_id = make_agent({"history_messages": 0})
    ctx = _context(db, agent_id, _conversation(db, agent_id, 20, summary="旧摘要"))
    assert _texts(ctx) == ["现在的问题"] and ctx.summary_pending is False


def _chat(client, headers, agent_id: int, **body) -> list[dict]:
    r = client.post(f"/api/v1/agents/{agent_id}/chat", headers=headers, json={"message": "现在的问题", **body})
    assert r.status_code == 200, r.text
    return [json.loads(part[6:]) for part in r.text.split("\n\n") if part.startswith("data: ")]


def test_summary_refresh_uses_the_same_limit(client, auth_headers, db, make_agent, monkeypatch):
    """折叠进摘要的边界必须与装配上下文时用的条数一致，否则会有一段历史既不在原文里、也不在摘要里。"""
    calls: list = []
    monkeypatch.setattr(chat_service, "schedule_summary_refresh", lambda *args: calls.append(args))
    monkeypatch.setattr(chat_service, "build_llm", lambda model, params=None: AnswerModel(messages=iter(["好的"])))
    agent_id = make_agent({"history_messages": 2})
    first = _chat(client, auth_headers, agent_id)[-1]["conversation_id"]
    for i in range(6):
        db.add(Message(conversation_id=first, role="user", content=f"补{i}"))
        db.add(Message(conversation_id=first, role="assistant", content=f"答{i}"))
    db.commit()
    assert calls == []
    _chat(client, auth_headers, agent_id, conversation_id=first)
    assert [(c[1], c[2]) for c in calls] == [(first, 2)]


def test_debug_uses_the_history_setting_being_edited(client, auth_headers, make_agent, monkeypatch):
    """装配页调试按编辑器里还没保存的设置截历史，和发布后线上的表现一致。"""
    monkeypatch.setattr(chat_service, "build_llm", lambda model, params=None: AnswerModel(messages=iter(["好的"])))
    agent = client.get(f"/api/v1/agents/{make_agent()}", headers=auth_headers).json()
    config = {k: agent[k] for k in ("name", "description", "system_prompt", "model_id", "params", "kb_ids", "tool_ids")}
    history = [{"role": "user", "content": "问1"}, {"role": "assistant", "content": "答1"}, {"role": "user", "content": "问2"}, {"role": "assistant", "content": "答2"}]
    for setting, expected in ((None, 4), (2, 2), (0, 0)):
        r = client.post(f"/api/v1/agents/{agent['id']}/debug-chat", headers=auth_headers, json={
            "message": "你好", "history": history, "config_source": "inline", "config": {**config, "chat_config": {"history_messages": setting}}})
        prompt = next(json.loads(p[6:]) for p in r.text.split("\n\n") if p.startswith("data: ") and '"prompt"' in p)
        assert prompt["history_count"] == expected, setting


def test_unbound_tools_are_not_declared_to_the_model(db, make_agent, client, auth_headers):
    """新建的智能体默认什么工具都不带；绑了内置工具才有，工具页停用后又没有了。"""
    bare = make_agent()
    assert _context(db, bare, _conversation(db, bare, 0)).tools == []
    tool_id = builtin_tool_id(client, auth_headers, "calculator")
    bound = make_agent(tool_ids=[tool_id])
    conv = _conversation(db, bound, 0)
    assert [t.name for t in _context(db, bound, conv).tools] == ["calculator"]
    client.post(f"/api/v1/tools/{tool_id}/toggle", headers=auth_headers)
    try:
        db.expire_all()
        assert _context(db, bound, conv).tools == []
    finally:
        client.post(f"/api/v1/tools/{tool_id}/toggle", headers=auth_headers)


def test_share_guests_keep_offline_builtins_only(db, make_agent, client, auth_headers):
    """分享访客默认不给会联网的工具：计算器照用，内置的 http_request 与 HTTP 工具一样拿掉。"""
    ids = [builtin_tool_id(client, auth_headers, n) for n in ("calculator", "http_request")]
    agent_id = make_agent(tool_ids=ids)
    ctx = chat_service.build_chat_context(db, agent_id, "现在的问题", _conversation(db, agent_id, 0), allow_http_tools=False)
    assert [t.name for t in ctx.tools] == ["calculator"]
    warnings = client.get(f"/api/v1/agents/{agent_id}/share", headers=auth_headers).json()["warnings"]
    assert any("http_request" in w and "calculator" not in w for w in warnings)


def test_own_tool_round_limit_ends_the_turn(client, auth_headers, db, make_agent, monkeypatch):
    monkeypatch.setattr(chat_service, "build_llm", lambda model, params=None: ToolLoopModel())
    agent_id = make_agent({"max_tool_iterations": 3}, tool_ids=[builtin_tool_id(client, auth_headers)])
    last = _chat(client, auth_headers, agent_id)[-1]
    assert last["type"] == "error" and last["finished_reason"] == "exceed_max_iters" and "（3）" in last["message"]
    run = db.query(Run).filter(Run.agent_id == agent_id).one()
    assert run.status == "failed" and "超过最大工具调用轮数（3）" in run.error


def test_chat_without_any_tool_still_answers(client, auth_headers, make_agent, monkeypatch):
    """工具列表为空时走的是同一张图：能正常流式回答，历史与问题都送到模型。"""
    seen: list = []

    class Recorder(ScriptedModel):
        def _stream(self, messages, *args, **kwargs):
            seen.append([m.content for m in messages if isinstance(m, HumanMessage)])
            yield from super()._stream(messages, *args, **kwargs)

    monkeypatch.setattr(chat_service, "build_llm", lambda model, params=None: Recorder(script=[("text", "不用工具也能答")]))
    events = _chat(client, auth_headers, make_agent())
    assert "".join(e["content"] for e in events if e["type"] == "delta") == "不用工具也能答" and seen == [["现在的问题"]]
