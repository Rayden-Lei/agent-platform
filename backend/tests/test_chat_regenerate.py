"""重新生成（docs/15 CH-06 的重新生成部分，D-23 线性失效标记）。

缺陷（2026-12-14 使用者反馈）：对话页点"重新生成"时，前端只是把上一个问题重发一遍，后端当成新的一轮——
会话里多存一条一模一样的用户消息，旧回答也留着；刷新后历史里是"两问两答"，模型下一轮还能看到被否定的旧回答。

修复后的口径：请求带 regenerate=true 时不新增用户消息，把"最后一条用户消息之后的回答"打上失效标记
（messages.superseded_at），基于原问题重答；失效的消息不进上下文、不进 GET messages、不计消息数与预览。

模型一律用桩（不发网络请求）：模型对话换 model_chat.build_model_context，智能体对话用 tests/fakes.use_llm。
"""
import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from app.api.v1.chat import ChatIn
from app.config import settings
from app.core.exceptions import BizError
from app.db.models import Conversation, Message, Run
from app.db.session import SessionLocal
from app.services import model_chat
from app.services.conversation_service import caller_for
from tests.fakes import AnswerModel, use_llm
from tests.test_chat_kinds import _use_model_llm


def _events(response) -> list[dict]:
    return [json.loads(line[len("data: "):]) for line in response.text.splitlines() if line.startswith("data: ")]


def _delta(events: list[dict]) -> str:
    return "".join(e["content"] for e in events if e["type"] == "delta")


@pytest.fixture
def make_model(client, auth_headers):
    """一个启用的模型行（对话时换成桩，只用来满足外键与可用性判定）。

    收尾：conversations.model_id 是 RESTRICT，先删本模型的会话（消息随之级联），用例手造的 running 运行记录
    改成 failed，免得留下"卡住的运行"影响别的用例，最后再删模型。
    """
    model = client.post("/api/v1/models", headers=auth_headers, json={
        "name": "pytest-regen-model-" + uuid.uuid4().hex[:6], "provider": "openai", "api_base": "https://example.com/v1",
        "api_key": "sk-test", "model_name": "m", "default_params": {},
    }).json()
    yield model
    db = SessionLocal()
    try:
        db.query(Run).filter(Run.model_id == model["id"], Run.status == "running").update({Run.status: "failed"}, synchronize_session=False)
        db.query(Conversation).filter(Conversation.model_id == model["id"]).delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()
    client.delete(f"/api/v1/models/{model['id']}", headers=auth_headers)


def _seed_run(conversation_id: int, model_id: int, status: str, message: str | None = None, started_minutes_ago: int = 0) -> None:
    """手造一条运行记录（可选带一条用户消息），模拟"上一轮失败""这一轮还在生成"或"早就卡住的幽灵运行"。"""
    db = SessionLocal()
    try:
        conv = db.get(Conversation, conversation_id)
        run = Run(run_type="chat", user_id=conv.user_id, model_id=model_id, conversation_id=conversation_id, status=status,
                  source="chat", input={"message": message or ""},
                  started_at=datetime.now(timezone.utc) - timedelta(minutes=started_minutes_ago))
        db.add(run)
        db.flush()
        if message is not None:
            db.add(Message(conversation_id=conversation_id, role="user", content=message, run_id=run.id))
        db.commit()
    finally:
        db.close()


def _model_chat(client, headers, model_id: int, body: dict):
    return client.post(f"/api/v1/models/{model_id}/chat", headers=headers, json=body)


def _first_turn(client, headers, model_id: int, monkeypatch, question: str = "把这段改简洁", answer: str = "旧回答") -> int:
    """先正常问一轮，返回会话 id。"""
    _use_model_llm(monkeypatch, AnswerModel(messages=iter([answer])))
    done = _events(_model_chat(client, headers, model_id, {"message": question}))[-1]
    assert done["type"] == "done"
    return done["conversation_id"]


def _rows(conversation_id: int) -> list[Message]:
    db = SessionLocal()
    try:
        return db.query(Message).filter(Message.conversation_id == conversation_id).order_by(Message.id).all()
    finally:
        db.close()


# --------------------------------------------------------------------------- 主流程

def test_regenerate_replaces_last_answer_without_storing_the_question_again(client, auth_headers, make_model, monkeypatch):
    """回归：重新生成不能再存一条同样的用户消息，旧回答打失效标记、新回答成为这一轮唯一的有效回答。"""
    conv_id = _first_turn(client, auth_headers, make_model["id"], monkeypatch)
    _use_model_llm(monkeypatch, AnswerModel(messages=iter(["新回答"])))
    events = _events(_model_chat(client, auth_headers, make_model["id"],
                                 {"message": "把这段改简洁", "conversation_id": conv_id, "regenerate": True}))
    assert _delta(events) == "新回答"
    assert events[-1]["type"] == "done" and events[-1]["conversation_id"] == conv_id

    rows = _rows(conv_id)
    assert [m.role for m in rows if m.role == "user"] == ["user"]  # 问题只存一次
    assert [(m.content, m.superseded_at is not None) for m in rows if m.role == "assistant"] == [("旧回答", True), ("新回答", False)]


def test_messages_list_count_and_preview_skip_superseded_answers(client, auth_headers, make_model, monkeypatch):
    """刷新对话页看到的历史、会话列表的消息数与预览，都只算有效消息。"""
    conv_id = _first_turn(client, auth_headers, make_model["id"], monkeypatch)
    _use_model_llm(monkeypatch, AnswerModel(messages=iter(["新回答"])))
    _model_chat(client, auth_headers, make_model["id"], {"message": "把这段改简洁", "conversation_id": conv_id, "regenerate": True})

    messages = client.get(f"/api/v1/conversations/{conv_id}/messages", headers=auth_headers).json()
    assert [(m["role"], m["content"]) for m in messages] == [("user", "把这段改简洁"), ("assistant", "新回答")]
    listed = client.get("/api/v1/conversations", headers=auth_headers,
                        params={"kind": "model", "target_id": make_model["id"]}).json()["items"]
    row = next(c for c in listed if c["id"] == conv_id)
    assert row["message_count"] == 2
    assert row["last_message_preview"] == "新回答"


def test_superseded_answer_never_reaches_the_model_context(client, auth_headers, make_model, monkeypatch):
    """被否定的旧回答不能再喂给模型：重新生成之后的上下文里只有原问题。"""
    conv_id = _first_turn(client, auth_headers, make_model["id"], monkeypatch)
    _use_model_llm(monkeypatch, AnswerModel(messages=iter(["新回答"])))
    _model_chat(client, auth_headers, make_model["id"], {"message": "把这段改简洁", "conversation_id": conv_id, "regenerate": True})
    db = SessionLocal()
    try:
        history = model_chat._history(db, conv_id, "下一句")
    finally:
        db.close()
    assert [m.content for m in history] == ["把这段改简洁", "新回答", "下一句"]


def test_regenerate_after_a_failed_turn_reuses_the_question(client, auth_headers, make_model, monkeypatch):
    """上一轮失败（没有落回答）时重新生成：同样不新增用户消息，直接对原问题重答。"""
    conv_id = _first_turn(client, auth_headers, make_model["id"], monkeypatch)
    # 模拟"第二轮失败"：只有用户消息、运行记录已是 failed，没有回答
    _seed_run(conv_id, make_model["id"], "failed", message="第二问")
    _use_model_llm(monkeypatch, AnswerModel(messages=iter(["第二问的回答"])))
    events = _events(_model_chat(client, auth_headers, make_model["id"],
                                 {"message": "第二问", "conversation_id": conv_id, "regenerate": True}))
    assert events[-1]["type"] == "done"
    assert [m.content for m in _rows(conv_id) if m.role == "user"] == ["把这段改简洁", "第二问"]


def test_agent_chat_regenerate_uses_the_same_rules(client, auth_headers, make_model, monkeypatch):
    """智能体对话走同一套：不新增用户消息、旧回答失效。"""
    agent = client.post("/api/v1/agents", headers=auth_headers, json={
        "name": "pytest-regen-agent-" + uuid.uuid4().hex[:6], "description": "", "system_prompt": "测试",
        "model_id": make_model["id"], "params": {}, "kb_ids": [], "tool_ids": [],
    }).json()
    try:
        assert client.post(f"/api/v1/agents/{agent['id']}/publish", headers=auth_headers).status_code == 200
        use_llm(monkeypatch, AnswerModel(messages=iter(["旧", "新"])))
        first = _events(client.post(f"/api/v1/agents/{agent['id']}/chat", headers=auth_headers, json={"message": "你好"}))[-1]
        conv_id = first["conversation_id"]
        again = _events(client.post(f"/api/v1/agents/{agent['id']}/chat", headers=auth_headers,
                                    json={"message": "你好", "conversation_id": conv_id, "regenerate": True}))
        assert _delta(again) == "新"
        rows = _rows(conv_id)
        assert [m.role for m in rows].count("user") == 1
        assert [m.content for m in rows if m.role == "assistant" and m.superseded_at is None] == ["新"]
    finally:
        client.delete(f"/api/v1/agents/{agent['id']}", headers=auth_headers)


# --------------------------------------------------------------------------- 拒绝路径

def test_regenerate_requires_an_existing_conversation():
    with pytest.raises(ValidationError, match="conversation_id"):
        ChatIn(message="你好", regenerate=True)


def test_regenerate_cannot_carry_client_message_id():
    """幂等键是"用户消息"上的约束，重新生成不落用户消息，两者混用语义不清，直接 422。"""
    with pytest.raises(ValidationError, match="client_message_id"):
        ChatIn(message="你好", conversation_id=1, regenerate=True, client_message_id="m-1")


def test_regenerate_with_a_stale_question_is_409(client, auth_headers, make_model, monkeypatch):
    """另一个标签页已经接着聊了：前端以为的"最后一个问题"已经不是最后一个，拒绝而不是重答错的那一轮。"""
    conv_id = _first_turn(client, auth_headers, make_model["id"], monkeypatch)
    before = len(_rows(conv_id))
    r = _model_chat(client, auth_headers, make_model["id"], {"message": "不是最后一个问题", "conversation_id": conv_id, "regenerate": True})
    assert r.status_code == 409
    assert "刷新" in r.json()["detail"]
    assert len(_rows(conv_id)) == before
    assert all(m.superseded_at is None for m in _rows(conv_id))  # 拒绝发生在写库之前


def test_regenerate_while_the_conversation_is_generating_is_409(client, auth_headers, make_model, monkeypatch):
    conv_id = _first_turn(client, auth_headers, make_model["id"], monkeypatch)
    _seed_run(conv_id, make_model["id"], "running")
    r = _model_chat(client, auth_headers, make_model["id"], {"message": "把这段改简洁", "conversation_id": conv_id, "regenerate": True})
    assert r.status_code == 409
    assert "正在生成" in r.json()["detail"]


def test_a_long_stuck_run_does_not_block_regenerate_forever(client, auth_headers, make_model, monkeypatch):
    """进程被杀后没收尾的幽灵运行（超过 STUCK_RUN_MINUTES 仍是 running）不算"正在生成"，否则这个会话永远不能重新生成。"""
    conv_id = _first_turn(client, auth_headers, make_model["id"], monkeypatch)
    _seed_run(conv_id, make_model["id"], "running", started_minutes_ago=settings.STUCK_RUN_MINUTES + 5)
    _use_model_llm(monkeypatch, AnswerModel(messages=iter(["新回答"])))
    events = _events(_model_chat(client, auth_headers, make_model["id"],
                                 {"message": "把这段改简洁", "conversation_id": conv_id, "regenerate": True}))
    assert events[-1]["type"] == "done"


def test_regenerate_on_workflow_chat_is_rejected(client, auth_headers):
    r = client.post("/api/v1/workflows/999999999/chat", headers=auth_headers,
                    json={"message": "你好", "conversation_id": 1, "regenerate": True})
    assert r.status_code == 400
    assert "工作流" in r.json()["detail"]


def test_regenerate_on_someone_elses_conversation_is_404(client, auth_headers, make_model, monkeypatch):
    """归属校验与续聊同一口径：拿别人的会话 id 重新生成，一律 404，不泄露存在性，也不动别人的消息。"""
    conv_id = _first_turn(client, auth_headers, make_model["id"], monkeypatch)
    other = client.post("/api/v1/users", headers=auth_headers, json={
        "username": "pytest-regen-dev-" + uuid.uuid4().hex[:6], "password": "developer123", "role": "developer"})
    assert other.status_code == 200, other.text
    db = SessionLocal()
    try:
        from app.db.models import User
        with pytest.raises(BizError) as exc:
            model_chat.prepare_model_chat(db, caller_for(db.get(User, other.json()["id"])), make_model["id"], "把这段改简洁",
                                          conv_id, regenerate=True)
        assert exc.value.status_code == 404
    finally:
        db.close()
        client.delete(f"/api/v1/users/{other.json()['id']}", headers=auth_headers)
    assert all(m.superseded_at is None for m in _rows(conv_id))


# --------------------------------------------------------------------------- 摘要边界

def test_regenerate_clears_a_summary_that_covers_superseded_messages(client, auth_headers, make_model, monkeypatch):
    """docs/06 第 4 节的预警：失效范围落进摘要已覆盖的区间时，摘要会引用已作废的内容，必须清掉三列。"""
    conv_id = _first_turn(client, auth_headers, make_model["id"], monkeypatch)
    answer_id = [m.id for m in _rows(conv_id) if m.role == "assistant"][0]
    db = SessionLocal()
    try:
        conv = db.get(Conversation, conv_id)
        conv.summary, conv.summary_upto_message_id = "旧摘要", answer_id
        db.commit()
    finally:
        db.close()
    _use_model_llm(monkeypatch, AnswerModel(messages=iter(["新回答"])))
    _model_chat(client, auth_headers, make_model["id"], {"message": "把这段改简洁", "conversation_id": conv_id, "regenerate": True})
    db = SessionLocal()
    try:
        conv = db.get(Conversation, conv_id)
        assert (conv.summary, conv.summary_upto_message_id, conv.summary_updated_at) == (None, None, None)
    finally:
        db.close()
