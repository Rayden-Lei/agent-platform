"""回答之后的附加小任务：自动起会话标题（docs/15 CH-20）与追问建议（CH-16）。

验收口径：默认关，一次额外的模型调用都不发生；标题只在界面会话的第一轮之后起、绝不盖掉使用者改过的标题；
追问只对最后一条正常答完的回答生成、结果缓存、不重复花钱；使用者发了新消息就取消；失败不报错；用量计进那一轮的成本。
"""
import asyncio
import json
import threading
import uuid

import pytest
from langchain_core.messages import AIMessage

from app.config import settings
from app.db.models import Conversation, LlmCall, Message, Run
from app.db.session import SessionLocal
from app.services import chat_extras, chat_service, settings_service
from app.services.conversation_service import Caller
from tests.fakes import AnswerModel

ANSWER = "住宿标准是每晚 500 元。"


class Side:
    """附加任务用的模型桩：记下收到的提示词；gate 不为空时等它放行，模拟慢模型。"""

    def __init__(self, text: str = "", error: Exception | None = None, delay: float = 0, gate: threading.Event | None = None):
        self.text, self.error, self.delay, self.gate = text, error, delay, gate
        self.prompts: list[str] = []
        self.cancelled = False

    def _reply(self) -> AIMessage:
        if self.error:
            raise self.error
        return AIMessage(content=self.text, usage_metadata={"input_tokens": 100, "output_tokens": 20, "total_tokens": 120})

    def invoke(self, prompt):
        self.prompts.append(prompt)
        if self.gate:
            assert self.gate.wait(5)
        return self._reply()

    async def ainvoke(self, prompt):
        self.prompts.append(prompt)
        try:
            await asyncio.sleep(self.delay)
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        return self._reply()


@pytest.fixture
def db():
    session = SessionLocal()
    yield session
    session.close()


@pytest.fixture
def side(monkeypatch):
    def _use(**kwargs) -> Side:
        model = Side(**kwargs)
        monkeypatch.setattr(chat_extras, "build_llm", lambda _model: model)
        return model
    return _use


@pytest.fixture
def titles_on(monkeypatch):
    monkeypatch.setattr(settings, "CHAT_AUTO_TITLE_ENABLED", True)
    settings_service.invalidate_cache()
    yield
    settings_service.invalidate_cache()


@pytest.fixture
def make_agent(client, auth_headers):
    model = client.post("/api/v1/models", headers=auth_headers, json={
        "name": "pytest-ex-model-" + uuid.uuid4().hex[:6], "provider": "openai", "api_base": "http://upstream.test/v1", "api_key": "sk-test",
        "model_name": "x", "default_params": {}, "price_input": 10, "price_output": 100}).json()
    made: list[int] = []

    def _make(**chat_config) -> int:
        r = client.post("/api/v1/agents", headers=auth_headers, json={
            "name": "pytest-ex-" + uuid.uuid4().hex[:6], "system_prompt": "你是助手", "model_id": model["id"], "chat_config": chat_config})
        assert r.status_code == 200, r.text
        made.append(r.json()["id"])
        assert client.post(f"/api/v1/agents/{made[-1]}/publish", headers=auth_headers).status_code == 200
        return made[-1]

    _make.model_id = model["id"]
    yield _make
    for aid in made:
        client.delete(f"/api/v1/agents/{aid}", headers=auth_headers)
    session = SessionLocal()
    session.query(Conversation).filter(Conversation.model_id == model["id"]).delete()
    session.commit()
    session.close()
    client.delete(f"/api/v1/models/{model['id']}", headers=auth_headers)


def _ask(client, headers, monkeypatch, path: str, message: str = "上海的住宿标准是多少", answer: str = ANSWER, **body) -> dict:
    """走一轮真实的对话接口，返回 done 事件；同时等后台起标题的线程跑完。"""
    monkeypatch.setattr(chat_service, "build_llm", lambda *a, **k: AnswerModel(messages=iter([answer])))
    r = client.post(path, headers=headers, json={"message": message, **body})
    assert r.status_code == 200, r.text
    done = [json.loads(p[6:]) for p in r.text.split("\n\n") if p.startswith("data: ")][-1]
    assert done["type"] == "done", done
    _join_titles()
    return done


def _join_titles() -> None:
    for t in threading.enumerate():
        if t.name.startswith("title-"):
            t.join(5)


def _conversation(client, headers, conversation_id: int) -> dict:
    return client.get(f"/api/v1/conversations/{conversation_id}", headers=headers).json()


def _suggest(client, headers, done: dict):
    return client.post(f"/api/v1/conversations/{done['conversation_id']}/messages/{done['message_id']}/suggested-questions", headers=headers)


# ---------------------------------------------------------------- 自动标题

def test_titles_are_off_by_default(client, auth_headers, monkeypatch, make_agent, side):
    model = side(text="差旅住宿标准")
    done = _ask(client, auth_headers, monkeypatch, f"/api/v1/agents/{make_agent()}/chat")
    conv = _conversation(client, auth_headers, done["conversation_id"])
    assert "title_pending" not in done and model.prompts == []
    assert (conv["title"], conv["title_source"]) == ("上海的住宿标准是多少", "auto")


def test_first_answer_gets_a_title_and_later_ones_do_not(client, auth_headers, db, monkeypatch, make_agent, side, titles_on):
    model = side(text="<think>想一想</think>\n标题：“差旅住宿标准”。")
    path = f"/api/v1/agents/{make_agent()}/chat"
    done = _ask(client, auth_headers, monkeypatch, path)
    conv = _conversation(client, auth_headers, done["conversation_id"])
    assert done["title_pending"] is True
    assert (conv["title"], conv["title_source"]) == ("差旅住宿标准", "model")
    assert "上海的住宿标准是多少" in model.prompts[0] and ANSWER in model.prompts[0]
    second = _ask(client, auth_headers, monkeypatch, path, "那北京呢", conversation_id=done["conversation_id"])
    assert "title_pending" not in second and len(model.prompts) == 1
    # 用量计进那一轮：桩回答自己没有用量，附加调用 100 进 20 出，按 10 / 100 元每百万折算
    run = db.get(Run, done["run_id"])
    assert run.token_usage["total_tokens"] == 120 and run.cost == pytest.approx(0.003)
    assert db.query(Run).filter(Run.conversation_id == done["conversation_id"]).count() == 2  # 起标题不算一次对话
    assert db.query(LlmCall).filter(LlmCall.run_id == done["run_id"], LlmCall.purpose == "title").count() == int(settings.LLM_LOG_ENABLED)


def test_model_conversations_get_titles_too(client, auth_headers, monkeypatch, make_agent, side, titles_on):
    from app.services import model_chat
    side(text="住宿标准")
    monkeypatch.setattr(model_chat, "build_llm", lambda *a, **k: AnswerModel(messages=iter([ANSWER])))
    done = _ask(client, auth_headers, monkeypatch, f"/api/v1/models/{make_agent.model_id}/chat")
    assert _conversation(client, auth_headers, done["conversation_id"])["title"] == "住宿标准"


def test_a_title_the_user_typed_meanwhile_wins(client, auth_headers, db, monkeypatch, make_agent, side, titles_on):
    """模型还在想的时候使用者自己改了标题：模型的结果作废。"""
    gate = threading.Event()
    side(text="差旅住宿标准", gate=gate)
    monkeypatch.setattr(chat_service, "build_llm", lambda *a, **k: AnswerModel(messages=iter([ANSWER])))
    r = client.post(f"/api/v1/agents/{make_agent()}/chat", headers=auth_headers, json={"message": "上海的住宿标准是多少"})
    done = json.loads([p for p in r.text.split("\n\n") if p.startswith("data: ")][-1][6:])
    cid = done["conversation_id"]
    before = client.put(f"/api/v1/conversations/{cid}", headers=auth_headers, json={"title": "我自己起的"}).json()
    gate.set()
    _join_titles()
    after = _conversation(client, auth_headers, cid)
    assert (after["title"], after["title_source"], after["updated_at"]) == ("我自己起的", "user", before["updated_at"])


@pytest.mark.parametrize("kwargs", [{"text": ""}, {"text": "这是一个很长很长的说明，模型没有按要求起标题而是把整件事又解释了一遍"}, {"error": RuntimeError("上游挂了")}])
def test_a_bad_title_keeps_the_original(client, auth_headers, monkeypatch, make_agent, side, titles_on, kwargs):
    side(**kwargs)
    done = _ask(client, auth_headers, monkeypatch, f"/api/v1/agents/{make_agent()}/chat")
    conv = _conversation(client, auth_headers, done["conversation_id"])
    assert (conv["title"], conv["title_source"]) == ("上海的住宿标准是多少", "auto")


def test_the_switch_lives_in_system_settings(client, auth_headers, titles_on):
    path = "/api/v1/system/settings"
    item = next(i for i in client.get(path, headers=auth_headers).json()["items"] if i["key"] == "chat_auto_title_enabled")
    assert (item["kind"], item["group"]) == ("bool", "chat")
    try:
        assert client.put(path, headers=auth_headers, json={"values": {"chat_auto_title_enabled": 1}}).status_code == 400
        saved = client.put(path, headers=auth_headers, json={"values": {"chat_auto_title_enabled": False}})
        item = next(i for i in saved.json()["items"] if i["key"] == "chat_auto_title_enabled")
        assert item["value"] is False and item["source"] == "db" and settings_service.runtime_value("chat_auto_title_enabled") is False
    finally:
        client.put(path, headers=auth_headers, json={"values": {"chat_auto_title_enabled": None}})


# ---------------------------------------------------------------- 追问建议

def test_suggestions_are_off_by_default(client, auth_headers, monkeypatch, make_agent, side):
    model = side(text="北京呢？")
    agent_id = make_agent()
    done = _ask(client, auth_headers, monkeypatch, f"/api/v1/agents/{agent_id}/chat")
    r = _suggest(client, auth_headers, done)
    assert r.status_code == 400 and "没有开启" in r.json()["detail"] and model.prompts == []
    assert client.get(f"/api/v1/agents/available/{agent_id}", headers=auth_headers).json()["suggested_questions"] is False


def test_suggestions_are_cleaned_cached_and_charged_once(client, auth_headers, db, monkeypatch, make_agent, side):
    model = side(text="1. 北京的住宿标准是多少？\n- “超标了怎么报销？”\n\n北京的住宿标准是多少？\n" + "长" * 61 + "\n2024 年的标准有变化吗？\n第四个问题？")
    agent_id = make_agent(suggested_questions=True)
    assert client.get(f"/api/v1/agents/available/{agent_id}", headers=auth_headers).json()["suggested_questions"] is True
    done = _ask(client, auth_headers, monkeypatch, f"/api/v1/agents/{agent_id}/chat")
    expected = ["北京的住宿标准是多少？", "超标了怎么报销？", "2024 年的标准有变化吗？"]
    assert _suggest(client, auth_headers, done).json() == {"items": expected}
    assert _suggest(client, auth_headers, done).json() == {"items": expected} and len(model.prompts) == 1
    history = client.get(f"/api/v1/conversations/{done['conversation_id']}/messages", headers=auth_headers).json()
    assert [m["suggested_questions"] for m in history] == [[], expected]
    run = db.get(Run, done["run_id"])
    assert run.token_usage["total_tokens"] == 120 and run.cost == pytest.approx(0.003)


def test_only_the_last_finished_answer_gets_suggestions(client, auth_headers, db, monkeypatch, make_agent, side):
    model = side(text="北京呢？")
    path = f"/api/v1/agents/{make_agent(suggested_questions=True)}/chat"
    first = _ask(client, auth_headers, monkeypatch, path)
    second = _ask(client, auth_headers, monkeypatch, path, "那北京呢", conversation_id=first["conversation_id"])
    assert _suggest(client, auth_headers, first).json() == {"items": []}
    assert _suggest(client, auth_headers, {**first, "message_id": second["user_message_id"]}).status_code == 400
    db.query(Message).filter(Message.id == second["message_id"]).update({Message.status: "cancelled"})
    db.commit()
    assert _suggest(client, auth_headers, second).json() == {"items": []}
    assert model.prompts == []


def test_failed_suggestions_are_empty_and_not_cached(client, auth_headers, db, monkeypatch, make_agent, side):
    side(error=RuntimeError("上游挂了"))
    done = _ask(client, auth_headers, monkeypatch, f"/api/v1/agents/{make_agent(suggested_questions=True)}/chat")
    r = _suggest(client, auth_headers, done)
    assert r.status_code == 200 and r.json() == {"items": []}
    assert db.get(Message, done["message_id"]).suggested_questions is None
    side(text="北京呢？")
    assert _suggest(client, auth_headers, done).json() == {"items": ["北京呢？"]}


def test_other_people_and_other_messages_are_not_found(client, auth_headers, caller_headers, monkeypatch, make_agent, side):
    side(text="北京呢？")
    path = f"/api/v1/agents/{make_agent(suggested_questions=True)}/chat"
    done = _ask(client, auth_headers, monkeypatch, path)
    other = _ask(client, auth_headers, monkeypatch, path)
    assert _suggest(client, caller_headers, done).status_code == 404
    assert _suggest(client, auth_headers, {**done, "message_id": other["message_id"]}).status_code == 404


@pytest.mark.parametrize("leaves", [True, False])
def test_new_message_or_timeout_really_cancels_the_call(client, auth_headers, db, monkeypatch, make_agent, side, leaves):
    """使用者走开（浏览器断开请求）或等太久：那次模型调用被真正取消，而不是在后台继续跑完。"""
    model = side(text="北京呢？", delay=30)
    monkeypatch.setattr(settings, "CHAT_SUGGESTIONS_TIMEOUT_SECONDS", 30 if leaves else 0.2)
    done = _ask(client, auth_headers, monkeypatch, f"/api/v1/agents/{make_agent(suggested_questions=True)}/chat")
    polls = iter([False, True])

    async def disconnected() -> bool:
        return leaves and next(polls, True)

    conv = db.get(Conversation, done["conversation_id"])
    caller = Caller(conv.channel, conv.user_id)

    async def _go():
        result = await asyncio.wait_for(
            chat_extras.suggest_questions(db, conv.id, done["message_id"], caller, None, disconnected), timeout=5)
        await asyncio.sleep(0)  # 让取消送达
        return result

    assert asyncio.run(_go()) == [] and model.cancelled
    db.expire_all()
    assert db.get(Message, done["message_id"]).suggested_questions is None
    assert chat_extras._suggesting == set()


def test_two_tabs_asking_at_once_cost_one_call(client, auth_headers, db, monkeypatch, make_agent, side):
    """同一条回答被两个标签页同时请求：只调一次模型，后来的那个先拿空列表，刷新后就能看到。"""
    model = side(text="北京呢？", delay=0.2)
    done = _ask(client, auth_headers, monkeypatch, f"/api/v1/agents/{make_agent(suggested_questions=True)}/chat")
    conv = db.get(Conversation, done["conversation_id"])
    conv_id, caller = conv.id, Caller(conv.channel, conv.user_id)

    async def connected() -> bool:
        return False

    async def _one() -> list[str]:
        session = SessionLocal()
        try:
            return await chat_extras.suggest_questions(session, conv_id, done["message_id"], caller, None, connected)
        finally:
            session.close()

    async def _both():
        return await asyncio.gather(_one(), _one())

    assert sorted(asyncio.run(_both())) == [[], ["北京呢？"]] and len(model.prompts) == 1
