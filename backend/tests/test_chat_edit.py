"""编辑重答与"同一会话同时只允许一个生成"（docs/15 CH-06，D-23 线性失效标记）。

编辑：请求带 edit_message_id 时，被编辑的那条用户消息和它之后的有效消息全部打失效标记，再落一条新问题重答；
不做分支树，旧消息行保留（管理面的对话日志能看到）。
并发：续聊、重新生成、编辑都先锁会话行，再看有没有 STUCK_RUN_MINUTES 之内开始、仍在 running 的运行，有则 409。

模型一律用桩（不发网络请求）。
"""
import uuid

import pytest
from pydantic import ValidationError

from app.api.v1.chat import ChatIn
from app.config import settings
from app.db.models import Conversation, Message
from app.db.session import SessionLocal
from app.services import model_chat
from tests.fakes import AnswerModel
from tests.test_chat_kinds import _use_model_llm
from tests.test_chat_regenerate import _events, _first_turn, _model_chat, _rows, _seed_run, make_model  # noqa: F401（make_model 是夹具）


def _ask(client, headers, model_id: int, conv_id: int, question: str, answer: str, monkeypatch) -> dict:
    """在已有会话里正常问一轮，返回 done 事件。"""
    _use_model_llm(monkeypatch, AnswerModel(messages=iter([answer])))
    done = _events(_model_chat(client, headers, model_id, {"message": question, "conversation_id": conv_id}))[-1]
    assert done["type"] == "done", done
    return done


def _live(conv_id: int) -> list[tuple[str, str]]:
    return [(m.role, m.content) for m in _rows(conv_id) if m.superseded_at is None]


# --------------------------------------------------------------------------- 编辑主流程

def test_edit_last_question_replaces_it_and_its_answer(client, auth_headers, make_model, monkeypatch):
    conv_id = _first_turn(client, auth_headers, make_model["id"], monkeypatch, question="原问题", answer="原回答")
    question_id = _rows(conv_id)[0].id
    _use_model_llm(monkeypatch, AnswerModel(messages=iter(["新回答"])))
    events = _events(_model_chat(client, auth_headers, make_model["id"],
                                 {"message": "改过的问题", "conversation_id": conv_id, "edit_message_id": question_id}))
    done = events[-1]
    assert done["type"] == "done"
    assert _live(conv_id) == [("user", "改过的问题"), ("assistant", "新回答")]
    rows = _rows(conv_id)
    assert [(m.content, m.superseded_at is not None) for m in rows] == [
        ("原问题", True), ("原回答", True), ("改过的问题", False), ("新回答", False)]
    assert done["user_message_id"] == rows[2].id  # 新问题的 id，前端据此可以再编辑一次
    assert rows[2].run_id == done["run_id"]


def test_edit_an_earlier_question_drops_everything_after_it(client, auth_headers, make_model, monkeypatch):
    """线性失效：改第一问，第二轮（基于旧问题展开的）一并失效，不做分支树。"""
    conv_id = _first_turn(client, auth_headers, make_model["id"], monkeypatch, question="第一问", answer="第一答")
    _ask(client, auth_headers, make_model["id"], conv_id, "第二问", "第二答", monkeypatch)
    first_id = _rows(conv_id)[0].id
    _use_model_llm(monkeypatch, AnswerModel(messages=iter(["新的第一答"])))
    _model_chat(client, auth_headers, make_model["id"], {"message": "新的第一问", "conversation_id": conv_id, "edit_message_id": first_id})
    assert _live(conv_id) == [("user", "新的第一问"), ("assistant", "新的第一答")]
    messages = client.get(f"/api/v1/conversations/{conv_id}/messages", headers=auth_headers).json()
    assert [m["content"] for m in messages] == ["新的第一问", "新的第一答"]


def test_edited_away_messages_never_reach_the_model_context(client, auth_headers, make_model, monkeypatch):
    conv_id = _first_turn(client, auth_headers, make_model["id"], monkeypatch, question="旧问", answer="旧答")
    _use_model_llm(monkeypatch, AnswerModel(messages=iter(["新答"])))
    _model_chat(client, auth_headers, make_model["id"], {"message": "新问", "conversation_id": conv_id, "edit_message_id": _rows(conv_id)[0].id})
    db = SessionLocal()
    try:
        history = model_chat._history(db, conv_id, "下一句")
    finally:
        db.close()
    assert [m.content for m in history] == ["新问", "新答", "下一句"]


def test_edit_clears_a_summary_that_covers_the_edited_message(client, auth_headers, make_model, monkeypatch):
    conv_id = _first_turn(client, auth_headers, make_model["id"], monkeypatch)
    rows = _rows(conv_id)
    db = SessionLocal()
    try:
        conv = db.get(Conversation, conv_id)
        conv.summary, conv.summary_upto_message_id = "旧摘要", rows[0].id  # 摘要恰好覆盖到被编辑的那条
        db.commit()
    finally:
        db.close()
    _use_model_llm(monkeypatch, AnswerModel(messages=iter(["新回答"])))
    _model_chat(client, auth_headers, make_model["id"], {"message": "新问题", "conversation_id": conv_id, "edit_message_id": rows[0].id})
    db = SessionLocal()
    try:
        conv = db.get(Conversation, conv_id)
        assert (conv.summary, conv.summary_upto_message_id) == (None, None)
    finally:
        db.close()


def test_admin_conversation_log_shows_superseded_messages_with_a_marker(client, auth_headers, make_model, monkeypatch):
    """对话页只给有效消息；管理面审阅要看全貌：被编辑掉的问题与回答一起返回，superseded_at 非空。"""
    conv_id = _first_turn(client, auth_headers, make_model["id"], monkeypatch, question="原问题", answer="原回答")
    _use_model_llm(monkeypatch, AnswerModel(messages=iter(["新回答"])))
    _model_chat(client, auth_headers, make_model["id"], {"message": "改过的问题", "conversation_id": conv_id, "edit_message_id": _rows(conv_id)[0].id})
    logged = client.get(f"/api/v1/conversation-logs/{conv_id}/messages", headers=auth_headers).json()
    assert [(m["content"], m["superseded_at"] is not None) for m in logged] == [
        ("原问题", True), ("原回答", True), ("改过的问题", False), ("新回答", False)]


# --------------------------------------------------------------------------- 编辑的拒绝路径

@pytest.mark.parametrize("body, fragment", [
    ({"message": "x", "edit_message_id": 1}, "conversation_id"),
    ({"message": "x", "conversation_id": 1, "edit_message_id": 1, "regenerate": True}, "不能同时使用"),
    ({"message": "x", "conversation_id": 1, "edit_message_id": 1, "client_message_id": "m-1"}, "client_message_id"),
    ({"message": "x", "conversation_id": 1, "edit_message_id": 0}, "greater than or equal"),
])
def test_edit_request_shape_is_validated(body, fragment):
    with pytest.raises(ValidationError, match=fragment):
        ChatIn(**body)


def test_editing_an_answer_or_a_message_from_another_conversation_is_404(client, auth_headers, make_model, monkeypatch):
    """edit_message_id 必须是本会话的用户消息；不区分"不存在"与"不是问题"，也不让拿 id 去碰别的会话。"""
    conv_id = _first_turn(client, auth_headers, make_model["id"], monkeypatch)
    other_id = _first_turn(client, auth_headers, make_model["id"], monkeypatch, question="别的会话")
    answer_id = _rows(conv_id)[1].id
    foreign_question_id = _rows(other_id)[0].id
    for target in (answer_id, foreign_question_id, 999999999):
        r = _model_chat(client, auth_headers, make_model["id"], {"message": "改", "conversation_id": conv_id, "edit_message_id": target})
        assert r.status_code == 404 and r.json()["detail"] == "要编辑的消息不存在"
    assert all(m.superseded_at is None for m in _rows(conv_id) + _rows(other_id))


def test_editing_an_already_replaced_message_is_409(client, auth_headers, make_model, monkeypatch):
    """另一个标签页已经改过这句：拒绝，而不是在失效的消息上再分叉一次。"""
    conv_id = _first_turn(client, auth_headers, make_model["id"], monkeypatch)
    stale_id = _rows(conv_id)[0].id
    _use_model_llm(monkeypatch, AnswerModel(messages=iter(["新回答"])))
    _model_chat(client, auth_headers, make_model["id"], {"message": "第一次改", "conversation_id": conv_id, "edit_message_id": stale_id})
    before = len(_rows(conv_id))
    r = _model_chat(client, auth_headers, make_model["id"], {"message": "第二次改", "conversation_id": conv_id, "edit_message_id": stale_id})
    assert r.status_code == 409 and "刷新" in r.json()["detail"]
    assert len(_rows(conv_id)) == before


def test_editing_with_a_blank_message_is_400_and_writes_nothing(client, auth_headers, make_model, monkeypatch):
    conv_id = _first_turn(client, auth_headers, make_model["id"], monkeypatch)
    r = _model_chat(client, auth_headers, make_model["id"], {"message": "   ", "conversation_id": conv_id, "edit_message_id": _rows(conv_id)[0].id})
    assert r.status_code == 400
    assert all(m.superseded_at is None for m in _rows(conv_id))


def test_edit_on_workflow_chat_is_rejected(client, auth_headers):
    r = client.post("/api/v1/workflows/999999999/chat", headers=auth_headers,
                    json={"message": "你好", "conversation_id": 1, "edit_message_id": 1})
    assert r.status_code == 400 and "工作流" in r.json()["detail"]


# --------------------------------------------------------------------------- 同一会话同时只允许一个生成

def test_sending_while_the_conversation_is_generating_is_409(client, auth_headers, make_model, monkeypatch):
    """另一个标签页还在生成（或连点了两次发送）：后一次拒绝，不落用户消息、不建运行记录。"""
    conv_id = _first_turn(client, auth_headers, make_model["id"], monkeypatch)
    _seed_run(conv_id, make_model["id"], "running")
    before = len(_rows(conv_id))
    r = _model_chat(client, auth_headers, make_model["id"], {"message": "插队", "conversation_id": conv_id})
    assert r.status_code == 409 and r.json()["detail"] == "该会话正在生成回复，请等它结束后再发送"
    assert len(_rows(conv_id)) == before


def test_editing_while_the_conversation_is_generating_is_409(client, auth_headers, make_model, monkeypatch):
    conv_id = _first_turn(client, auth_headers, make_model["id"], monkeypatch)
    _seed_run(conv_id, make_model["id"], "running")
    r = _model_chat(client, auth_headers, make_model["id"], {"message": "改", "conversation_id": conv_id, "edit_message_id": _rows(conv_id)[0].id})
    assert r.status_code == 409 and "再编辑" in r.json()["detail"]
    assert all(m.superseded_at is None for m in _rows(conv_id))


def test_a_long_stuck_run_does_not_block_sending_forever(client, auth_headers, make_model, monkeypatch):
    """超过 STUCK_RUN_MINUTES 仍是 running 的幽灵运行（进程被杀没收尾）不算"正在生成"。"""
    conv_id = _first_turn(client, auth_headers, make_model["id"], monkeypatch)
    _seed_run(conv_id, make_model["id"], "running", started_minutes_ago=settings.STUCK_RUN_MINUTES + 5)
    _ask(client, auth_headers, make_model["id"], conv_id, "第二问", "第二答", monkeypatch)


def test_generating_in_one_conversation_does_not_block_another(client, auth_headers, make_model, monkeypatch):
    busy = _first_turn(client, auth_headers, make_model["id"], monkeypatch)
    idle = _first_turn(client, auth_headers, make_model["id"], monkeypatch, question="另一个会话")
    _seed_run(busy, make_model["id"], "running")
    _ask(client, auth_headers, make_model["id"], idle, "照常发", "照常答", monkeypatch)


def test_retrying_the_same_client_message_id_while_running_keeps_the_specific_409(client, auth_headers, make_model, monkeypatch):
    """幂等重试优先于"会话正忙"：同一个 client_message_id 还在处理时，给"该消息正在处理"，调用方知道该等而不是换 id。"""
    conv_id = _first_turn(client, auth_headers, make_model["id"], monkeypatch)
    _seed_run(conv_id, make_model["id"], "running", message="第二问")
    db = SessionLocal()
    try:
        last_user = db.query(Message).filter(Message.conversation_id == conv_id, Message.role == "user").order_by(Message.id.desc()).first()
        last_user.client_message_id = "m-" + uuid.uuid4().hex[:8]
        key = last_user.client_message_id
        db.commit()
    finally:
        db.close()
    r = _model_chat(client, auth_headers, make_model["id"], {"message": "第二问", "conversation_id": conv_id, "client_message_id": key})
    assert r.status_code == 409 and "该消息正在处理" in r.json()["detail"]
