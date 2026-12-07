"""智能体运营分析（docs/15 OP-07）与工作台开发者视角（OP-19 后半）。

覆盖：活跃 / 新增用户、会话与平均轮数、满意度、首字耗时、按来源拆分、/stats/agents 的
排序白名单 / 限量 / mine，以及对话成功后 runs.first_token_ms 的写入与失败时的 NULL。

聚合数据直接按显式时间戳造行（窗口边界要可控），对话用例走 tests/fakes 的桩模型，不发网络请求。
"""
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.db.models import Agent, Conversation, Message, MessageFeedback, Run
from app.db.session import SessionLocal
from app.services import chat_service
from tests.fakes import AnswerModel, use_llm

OUTSIDE = timedelta(days=60)  # 任何 days ≤ 30 的窗口都覆盖不到


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _me(client, auth_headers) -> int:
    return client.get("/api/v1/auth/me", headers=auth_headers).json()["id"]


@pytest.fixture
def make_agent(client, auth_headers):
    """造智能体；publish=True 时发布（对话用例需要线上版本，纯统计造数不需要）。"""
    model = client.post("/api/v1/models", headers=auth_headers, json={
        "name": "pytest-engagement-model-" + uuid.uuid4().hex[:6], "provider": "openai", "api_base": "https://example.com/v1",
        "api_key": "sk-test", "model_name": "m", "default_params": {},
    }).json()
    created: list[int] = []

    def _make(publish: bool = False) -> dict:
        a = client.post("/api/v1/agents", headers=auth_headers, json={
            "name": "pytest-engagement-" + uuid.uuid4().hex[:6], "description": "", "system_prompt": "测试", "model_id": model["id"],
            "params": {}, "kb_ids": [], "tool_ids": [],
        }).json()
        if publish:
            assert client.post(f"/api/v1/agents/{a['id']}/publish", headers=auth_headers).status_code == 200
        created.append(a["id"])
        return a

    yield _make
    for aid in created:
        client.delete(f"/api/v1/agents/{aid}", headers=auth_headers)
    client.delete(f"/api/v1/models/{model['id']}", headers=auth_headers)


def _conversation(db, agent_id: int, user_id: int, *, created_at: datetime, channel: str = "ui",
                  end_user: str | None = None) -> Conversation:
    conv = Conversation(kind="agent", agent_id=agent_id, user_id=user_id, channel=channel,
                        end_user=end_user, created_at=created_at)
    db.add(conv)
    db.commit()
    db.refresh(conv)
    return conv


def _message(db, conv: Conversation, role: str, created_at: datetime) -> Message:
    msg = Message(conversation_id=conv.id, role=role, content="x", created_at=created_at)
    db.add(msg)
    db.commit()
    db.refresh(msg)
    return msg


def _feedback(db, conv: Conversation, message: Message, rating: str, created_at: datetime) -> None:
    db.add(MessageFeedback(message_id=message.id, conversation_id=conv.id, rating=rating, created_at=created_at))
    db.commit()


def _run(db, agent_id: int, user_id: int, *, started_at: datetime, status: str = "success", source: str = "chat",
         first_token_ms: int | None = None, prompt: int = 0, completion: int = 0, cost: float | None = None) -> Run:
    run = Run(run_type="chat", agent_id=agent_id, user_id=user_id, status=status, source=source, started_at=started_at,
              first_token_ms=first_token_ms, cost=cost,
              token_usage={"prompt_tokens": prompt, "completion_tokens": completion, "total_tokens": prompt + completion})
    db.add(run)
    db.commit()
    db.refresh(run)
    return run


def _seed_engagement(client, auth_headers, agent_id: int) -> None:
    """窗口内 3 个新使用者 + 1 个窗口前就来的使用者；一条窗口外会话、一条调试运行、一条窗口外运行。"""
    now, before = _now(), _now() - OUTSIDE
    uid = _me(client, auth_headers)
    db = SessionLocal()
    try:
        # conv1：登录用户，窗口内新建；2 条用户消息 + 1 条助手消息，助手消息被赞
        c1 = _conversation(db, agent_id, uid, created_at=now)
        _message(db, c1, "user", now)
        _message(db, c1, "user", now)
        a1 = _message(db, c1, "assistant", now)
        _feedback(db, c1, a1, "like", now)
        # conv2：同一登录用户但不同终端用户（API Key 背后的 end_user），助手消息被踩
        c2 = _conversation(db, agent_id, uid, created_at=now, channel="api", end_user="u1")
        _message(db, c2, "user", now)
        a2 = _message(db, c2, "assistant", now)
        _feedback(db, c2, a2, "dislike", now)
        # conv3：又一个终端用户；用户消息上的反馈不计入满意度
        c3 = _conversation(db, agent_id, uid, created_at=now, channel="api", end_user="u2")
        u3 = _message(db, c3, "user", now)
        _message(db, c3, "assistant", now)
        _feedback(db, c3, u3, "like", now)
        # conv4：窗口前创建、但窗口内有新消息 —— 算活跃、不算新增
        c4 = _conversation(db, agent_id, uid, created_at=before, channel="api", end_user="u3")
        _message(db, c4, "user", now)
        # conv5：窗口前创建、消息也在窗口外 —— 既不算活跃也不算新增
        c5 = _conversation(db, agent_id, uid, created_at=before, channel="api", end_user="u4")
        _message(db, c5, "user", before)
        # 运行：窗口内 2 条有首字、1 条失败无首字；调试与窗口外各一条不应计入
        _run(db, agent_id, uid, started_at=now, first_token_ms=120, prompt=10, completion=5, cost=0.001)
        _run(db, agent_id, uid, started_at=now, first_token_ms=200, prompt=20, completion=10, cost=0.002)
        _run(db, agent_id, uid, started_at=now, status="failed", source="api_key")
        _run(db, agent_id, uid, started_at=now, source="debug", first_token_ms=999, prompt=1000, completion=1000, cost=9.0)
        _run(db, agent_id, uid, started_at=before, first_token_ms=5000, prompt=500, completion=500, cost=5.0)
    finally:
        db.close()


def test_engagement_aggregates_usage_and_people(client, auth_headers, make_agent):
    agent = make_agent()
    _seed_engagement(client, auth_headers, agent["id"])

    r = client.get(f"/api/v1/stats/agents/{agent['id']}/engagement", headers=auth_headers, params={"days": 7})
    assert r.status_code == 200, r.text
    body = r.json()
    # 使用者按 (user_id, channel, api_key_id, end_user, share_id) 去重：登录用户 + 3 个终端用户
    assert body["active_users"] == 4
    # 窗口前就有的 u3 不算新增
    assert body["new_users"] == 3
    assert body["conversations"] == 3
    assert body["avg_turns"] == 1.3  # (2 + 1 + 1) / 3
    assert body["likes"] == 1 and body["dislikes"] == 1 and body["satisfaction"] == 0.5
    # 调试运行与窗口外运行都不计入首字
    assert body["avg_first_token_ms"] == 160 and body["p95_first_token_ms"] == 196
    assert (body["prompt_tokens"], body["completion_tokens"], body["total_tokens"]) == (30, 15, 45)
    assert body["total_cost"] == 0.003
    assert body["by_channel"] == [{"source": "chat", "total": 2, "success": 2},
                                  {"source": "api_key", "total": 1, "success": 0}]


def test_engagement_empty_agent_returns_nulls(client, auth_headers, make_agent):
    agent = make_agent()
    body = client.get(f"/api/v1/stats/agents/{agent['id']}/engagement", headers=auth_headers, params={"days": 7}).json()
    assert body["active_users"] == 0 and body["new_users"] == 0 and body["conversations"] == 0
    assert body["avg_turns"] is None
    assert body["satisfaction"] is None and body["likes"] == 0 and body["dislikes"] == 0  # 分母 0
    assert body["avg_first_token_ms"] is None and body["p95_first_token_ms"] is None  # 没有首字数据
    assert body["total_tokens"] == 0 and body["total_cost"] == 0.0 and body["by_channel"] == []


def test_engagement_404_and_forbidden(client, auth_headers, caller_headers):
    assert client.get("/api/v1/stats/agents/999999999/engagement", headers=auth_headers).status_code == 404
    assert client.get("/api/v1/stats/agents/999999999/engagement", headers=caller_headers).status_code == 403
    assert client.get("/api/v1/stats/agents", headers=caller_headers, params={"mine": True}).status_code == 403


def _ids(r) -> list[int]:
    return [i["agent_id"] for i in r.json()["items"]]


def test_agents_default_response_unchanged(client, auth_headers, make_agent):
    agent = make_agent()
    body = client.get("/api/v1/stats/agents", headers=auth_headers, params={"days": 7, "agent_id": agent["id"]}).json()
    item = body["items"][0]
    assert set(item) == {"agent_id", "name", "status", "model_id", "model_name", "conversations", "messages", "last_run_at",
                         "total", "success", "failed", "cancelled", "awaiting_review", "running",
                         "prompt_tokens", "completion_tokens", "total_tokens", "cost", "avg_latency_ms", "success_rate"}
    # 不传新参数与显式 sort=runs&order=desc 完全一致
    explicit = client.get("/api/v1/stats/agents", headers=auth_headers, params={"days": 7, "sort": "runs", "order": "desc"})
    assert _ids(explicit) == _ids(client.get("/api/v1/stats/agents", headers=auth_headers, params={"days": 7}))


def test_agents_sort_limit_and_mine(client, auth_headers, make_agent):
    mine = make_agent()
    uid = _me(client, auth_headers)
    db = SessionLocal()
    try:
        # 直接造一个不属于任何人的智能体：mine=true 时不应出现
        foreign = Agent(name="pytest-engagement-foreign-" + uuid.uuid4().hex[:6], description="", system_prompt="x",
                        model_id=mine["model_id"], params={}, kb_ids=[], tool_ids=[], status="draft", created_by=None)
        db.add(foreign)
        db.commit()
        db.refresh(foreign)
        foreign_id = foreign.id
        now = _now()
        _run(db, mine["id"], uid, started_at=now)
        _run(db, mine["id"], uid, started_at=now, status="failed")
    finally:
        db.close()
    try:
        # 排序白名单：每个字段都返回 200，且 runs / total_tokens 单调
        for sort in ("runs", "success_rate", "total_tokens", "total_cost", "conversations", "last_run_at"):
            r = client.get("/api/v1/stats/agents", headers=auth_headers, params={"days": 7, "sort": sort})
            assert r.status_code == 200, (sort, r.text)
        desc = client.get("/api/v1/stats/agents", headers=auth_headers, params={"days": 7, "sort": "runs", "order": "desc"}).json()["items"]
        assert [i["total"] for i in desc] == sorted([i["total"] for i in desc], reverse=True)
        asc = client.get("/api/v1/stats/agents", headers=auth_headers, params={"days": 7, "sort": "runs", "order": "asc"}).json()["items"]
        assert [i["total"] for i in asc] == sorted([i["total"] for i in asc])
        # 非白名单 / 非法参数 422
        assert client.get("/api/v1/stats/agents", headers=auth_headers, params={"sort": "name"}).status_code == 422
        assert client.get("/api/v1/stats/agents", headers=auth_headers, params={"order": "up"}).status_code == 422
        assert client.get("/api/v1/stats/agents", headers=auth_headers, params={"limit": 0}).status_code == 422
        assert client.get("/api/v1/stats/agents", headers=auth_headers, params={"limit": 101}).status_code == 422
        # limit
        assert len(client.get("/api/v1/stats/agents", headers=auth_headers, params={"days": 7, "limit": 1}).json()["items"]) == 1
        # mine：只返回当前用户创建的智能体（按 agent_id 定位，避免受库里其他数据影响）
        assert _ids(client.get("/api/v1/stats/agents", headers=auth_headers, params={"days": 7, "mine": True, "agent_id": mine["id"]})) == [mine["id"]]
        assert _ids(client.get("/api/v1/stats/agents", headers=auth_headers, params={"days": 7, "mine": True, "agent_id": foreign_id})) == []
        assert _ids(client.get("/api/v1/stats/agents", headers=auth_headers, params={"days": 7, "mine": False, "agent_id": foreign_id})) == [foreign_id]
    finally:
        client.delete(f"/api/v1/agents/{foreign_id}", headers=auth_headers)


def _chat(client, headers, agent_id: int, message: str):
    return client.post(f"/api/v1/agents/{agent_id}/chat", headers=headers, json={"message": message})


def test_chat_success_records_first_token_ms(client, auth_headers, make_agent, monkeypatch):
    agent = make_agent(publish=True)
    use_llm(monkeypatch, AnswerModel(messages=iter(["你好 世界"])))
    assert _chat(client, auth_headers, agent["id"], "打个招呼").status_code == 200
    db = SessionLocal()
    try:
        run = db.query(Run).filter(Run.agent_id == agent["id"]).one()
        assert run.status == "success" and run.first_token_ms is not None and run.first_token_ms >= 0
    finally:
        db.close()


def test_first_token_write_failure_does_not_fail_the_turn(client, auth_headers, make_agent, monkeypatch):
    """首字耗时是统计旁路：写库失败时这一轮照样成功收尾（回答已经流给用户、也已落库），不能被记成失败。"""
    from app.services import run_service

    agent = make_agent(publish=True)
    use_llm(monkeypatch, AnswerModel(messages=iter(["你好 世界"])))

    def _boom(*args, **kwargs):
        raise RuntimeError("首字耗时写库失败")

    monkeypatch.setattr(run_service, "set_first_token_ms", _boom)
    res = _chat(client, auth_headers, agent["id"], "打个招呼")
    assert res.status_code == 200
    assert '"type": "error"' not in res.text and "event: error" not in res.text, res.text[-500:]
    db = SessionLocal()
    try:
        run = db.query(Run).filter(Run.agent_id == agent["id"]).one()
        assert run.status == "success" and run.first_token_ms is None
    finally:
        db.close()


def test_chat_failure_leaves_first_token_null(client, auth_headers, make_agent, monkeypatch):
    agent = make_agent(publish=True)

    def _boom(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(chat_service, "build_chat_context", _boom)
    _chat(client, auth_headers, agent["id"], "会失败")
    db = SessionLocal()
    try:
        run = db.query(Run).filter(Run.agent_id == agent["id"]).one()
        assert run.status == "failed" and run.first_token_ms is None
    finally:
        db.close()
