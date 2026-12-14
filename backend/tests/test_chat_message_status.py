"""回答的结束状态（docs/15 CH-06 的消息状态部分）：失败、被停止的回答也落库，带 status / error。

缺陷（docs/15 2.3 第 8 条）：一轮失败时不落助手消息，"[错误] …"只拼在前端正文里——刷新后只剩一条孤零零的问题；
被停止的回答落了库，但和正常答完的分不出来。

修复后的口径：
- 失败：落一条 status=failed 的回答，正文是出错前已生成的部分（可能为空），error 是脱敏后给使用者看的文案；
  内部原因只进 runs.error。error 事件带 message_id（这条回答）与 user_message_id（这一轮的问题）。
- 停止：落一条 status=cancelled 的回答，一个字没生成也落（正文为空）。
- failed 与空正文的回答不进模型上下文、不当列表预览；GET messages 照常返回，界面据此显示"生成失败 + 重试"。

模型一律用桩（不发网络请求）。
"""
import asyncio

from langchain_core.language_models.chat_models import BaseChatModel, generate_from_stream
from langchain_core.messages import AIMessageChunk
from langchain_core.outputs import ChatGenerationChunk

from app.core.exceptions import BizError
from app.db.models import Run, User
from app.db.session import SessionLocal
from app.services import chat_runner, model_chat
from app.services.conversation_service import caller_for
from tests.fakes import AnswerModel
from tests.test_chat_kinds import _use_model_llm
from tests.test_chat_regenerate import _events, _first_turn, _model_chat, _rows, make_model  # noqa: F401（make_model 是夹具）

INTERNAL_DETAIL = "upstream 502 from http://10.0.0.8:9000/v1"


class HalfThenBoom(BaseChatModel):
    """先吐一段正文、再抛内部异常的流式桩：模拟上游在回答中途断掉。"""

    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        yield ChatGenerationChunk(message=AIMessageChunk(content="半截回答"))
        raise RuntimeError(INTERNAL_DETAIL)

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        return generate_from_stream(self._stream(messages, stop, run_manager, **kwargs))

    def bind_tools(self, tools, **kwargs):
        return self

    @property
    def _llm_type(self) -> str:
        return "pytest-half-then-boom"


def _run(run_id: int) -> Run:
    db = SessionLocal()
    try:
        return db.get(Run, run_id)
    finally:
        db.close()


# --------------------------------------------------------------------------- 失败

def test_failure_mid_stream_stores_a_failed_answer_with_the_partial_text(client, auth_headers, make_model, monkeypatch):
    """回归：上游中途断掉时，已生成的半截与"生成失败"都要留在会话里，刷新后能看到、能重试。"""
    conv_id = _first_turn(client, auth_headers, make_model["id"], monkeypatch)
    _use_model_llm(monkeypatch, HalfThenBoom())
    events = _events(_model_chat(client, auth_headers, make_model["id"], {"message": "第二问", "conversation_id": conv_id}))
    error = events[-1]
    assert error["type"] == "error" and error["message"].startswith("生成失败，请稍后重试")

    answer = _rows(conv_id)[-1]
    question = _rows(conv_id)[-2]
    assert (answer.role, answer.status, answer.content) == ("assistant", "failed", "半截回答")
    assert answer.error == error["message"]                       # 落库的是给使用者看的那句
    assert INTERNAL_DETAIL not in answer.error                    # 内部地址不进消息
    assert (error["message_id"], error["user_message_id"]) == (answer.id, question.id)
    run = _run(answer.run_id)
    assert run.status == "failed" and INTERNAL_DETAIL in run.error  # 内部原因只在运行记录里


def test_failure_before_any_output_stores_an_empty_failed_answer(client, auth_headers, make_model, monkeypatch):
    """上下文装配就失败（例如模型刚被停用）：正文为空的 failed 回答，error 是业务文案原样。"""
    conv_id = _first_turn(client, auth_headers, make_model["id"], monkeypatch)

    def _unavailable(*args, **kwargs):
        raise BizError(400, "模型不可用")

    monkeypatch.setattr(model_chat, "build_model_context", _unavailable)
    events = _events(_model_chat(client, auth_headers, make_model["id"], {"message": "第二问", "conversation_id": conv_id}))
    assert events[-1]["type"] == "error" and events[-1]["message"] == "模型不可用"
    answer = _rows(conv_id)[-1]
    assert (answer.status, answer.content, answer.error) == ("failed", "", "模型不可用")
    assert events[-1]["message_id"] == answer.id


def test_messages_api_returns_status_and_error(client, auth_headers, make_model, monkeypatch):
    """刷新后界面靠 status / error 显示"生成失败 + 原因"，正常回答是 complete、error 为空。"""
    conv_id = _first_turn(client, auth_headers, make_model["id"], monkeypatch)
    _use_model_llm(monkeypatch, HalfThenBoom())
    _model_chat(client, auth_headers, make_model["id"], {"message": "第二问", "conversation_id": conv_id})
    rows = client.get(f"/api/v1/conversations/{conv_id}/messages", headers=auth_headers).json()
    assert [(m["role"], m["status"]) for m in rows] == [("user", "complete"), ("assistant", "complete"),
                                                         ("user", "complete"), ("assistant", "failed")]
    assert rows[1]["error"] is None and rows[3]["error"].startswith("生成失败")
    assert all(m["superseded_at"] is None for m in rows)


def test_failed_answer_never_reaches_the_model_context(client, auth_headers, make_model, monkeypatch):
    """半截的失败回答不喂给模型：下一轮的上下文里那一问后面直接接下一问。"""
    conv_id = _first_turn(client, auth_headers, make_model["id"], monkeypatch, answer="旧回答")
    _use_model_llm(monkeypatch, HalfThenBoom())
    _model_chat(client, auth_headers, make_model["id"], {"message": "第二问", "conversation_id": conv_id})
    db = SessionLocal()
    try:
        history = model_chat._history(db, conv_id, "第三问")
    finally:
        db.close()
    assert [m.content for m in history] == ["把这段改简洁", "旧回答", "第二问", "第三问"]


def test_regenerate_supersedes_a_stored_failed_answer(client, auth_headers, make_model, monkeypatch):
    """失败的回答落库后点"重试"（重新生成）：失败那条打失效标记，问题不重复存。"""
    conv_id = _first_turn(client, auth_headers, make_model["id"], monkeypatch)
    _use_model_llm(monkeypatch, HalfThenBoom())
    _model_chat(client, auth_headers, make_model["id"], {"message": "第二问", "conversation_id": conv_id})
    _use_model_llm(monkeypatch, AnswerModel(messages=iter(["第二问的回答"])))
    events = _events(_model_chat(client, auth_headers, make_model["id"],
                                 {"message": "第二问", "conversation_id": conv_id, "regenerate": True}))
    assert events[-1]["type"] == "done"
    live = [(m.role, m.content, m.status) for m in _rows(conv_id) if m.superseded_at is None]
    assert live == [("user", "把这段改简洁", "complete"), ("assistant", "旧回答", "complete"),
                    ("user", "第二问", "complete"), ("assistant", "第二问的回答", "complete")]


def test_done_and_response_headers_carry_the_ids_of_this_turn(client, auth_headers, make_model, monkeypatch):
    """前端刚发出的问题靠 user_message_id 拿到 id，才能就地编辑；响应头在第一个事件之前就给出会话与问题 id，
    使用者中途点"停止"（收不到 done）时也不丢。"""
    _use_model_llm(monkeypatch, AnswerModel(messages=iter(["回答"])))
    response = _model_chat(client, auth_headers, make_model["id"], {"message": "你好"})
    done = _events(response)[-1]
    question = _rows(done["conversation_id"])[0]
    assert question.role == "user" and done["user_message_id"] == question.id
    assert response.headers["X-Conversation-Id"] == str(done["conversation_id"])
    assert response.headers["X-User-Message-Id"] == str(question.id)


# --------------------------------------------------------------------------- 停止

def _stop_after(model_id: int, user_id: int, first_event_type: str) -> int:
    """直接驱动模型对话执行器，收到 first_event_type 事件后关闭生成器（等同客户端断开），返回会话 id。"""
    db = SessionLocal()
    try:
        prepared, _ = model_chat.prepare_model_chat(db, caller_for(db.get(User, user_id)), model_id, "请停下")
    finally:
        db.close()
    turn = chat_runner.ModelTurn(model_id=model_id, user_id=user_id, message=prepared.message, conversation_id=prepared.conversation_id,
                                 run_id=prepared.run_id, user_message_id=prepared.user_message_id)

    async def _drive():
        gen = chat_runner.stream_model(turn)
        async for event in gen:
            if event["type"] == first_event_type:
                break
        await gen.aclose()

    asyncio.run(_drive())
    return prepared.conversation_id


def test_stop_mid_answer_stores_a_cancelled_answer(client, auth_headers, make_model, monkeypatch):
    me = client.get("/api/v1/auth/me", headers=auth_headers).json()
    _use_model_llm(monkeypatch, AnswerModel(messages=iter(["第一段 第二段 第三段"])))
    conv_id = _stop_after(make_model["id"], me["id"], "delta")
    answer = _rows(conv_id)[-1]
    assert answer.role == "assistant" and answer.status == "cancelled"
    assert answer.content and "第三段" not in answer.content  # 只有停止前的那部分
    assert _run(answer.run_id).status == "cancelled"


def test_stop_before_any_output_stores_an_empty_cancelled_answer_outside_the_context(client, auth_headers, make_model, monkeypatch):
    """一个字没生成就停了：照样落一条空的 cancelled 回答（刷新后能就地重答），但它不进上下文、不当预览。"""
    me = client.get("/api/v1/auth/me", headers=auth_headers).json()
    _use_model_llm(monkeypatch, AnswerModel(messages=iter(["不会出现"])))
    conv_id = _stop_after(make_model["id"], me["id"], "citations")
    answer = _rows(conv_id)[-1]
    assert (answer.role, answer.status, answer.content) == ("assistant", "cancelled", "")
    db = SessionLocal()
    try:
        history = model_chat._history(db, conv_id, "下一句")
    finally:
        db.close()
    assert [m.content for m in history] == ["请停下", "下一句"]
    listed = client.get("/api/v1/conversations", headers=auth_headers,
                        params={"kind": "model", "target_id": make_model["id"]}).json()["items"]
    assert next(c for c in listed if c["id"] == conv_id)["last_message_preview"] == "请停下"
