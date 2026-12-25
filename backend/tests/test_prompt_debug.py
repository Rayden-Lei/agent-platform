"""提示词调试台（docs/15 RS-12，FR-091）：没保存的提示词直接问模型，不留会话与运行记录，只进模型调用日志。

模型换成桩（monkeypatch prompt_debug.build_llm），其余链路走真实代码。
"""
import json
import uuid

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from app.api.v1.chat import DEBUG_HISTORY_MAX_CHARS, DEBUG_HISTORY_MAX_ITEMS
from app.db.models import Conversation, LlmCall, Run
from app.db.session import SessionLocal
from app.model_gateway import breaker
from app.services import prompt_debug
from tests.fakes import ScriptedModel

URL = "/api/v1/prompt-templates/debug"


class RecordingModel(ScriptedModel):
    """记下实际收到的消息，断言"模型看到的到底是什么"。"""

    seen: list = []

    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        self.seen.append(list(messages))
        yield from super()._stream(messages, stop, run_manager, **kwargs)


class BrokenModel(ScriptedModel):
    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        raise RuntimeError("上游内部地址 http://10.0.0.8 拒绝连接")
        yield


@pytest.fixture
def model(client, auth_headers):
    r = client.post("/api/v1/models", headers=auth_headers, json={
        "name": "pytest-prompt-debug-" + uuid.uuid4().hex[:6], "provider": "openai", "api_base": "http://upstream.test/v1",
        "api_key": "sk-test", "model_name": "x", "default_params": {}, "price_input": 1, "price_output": 2})
    assert r.status_code == 200, r.text
    yield r.json()
    breaker.reset(r.json()["id"])
    db = SessionLocal()
    db.query(LlmCall).filter(LlmCall.model_id == r.json()["id"]).delete()
    db.commit()
    db.close()
    client.delete(f"/api/v1/models/{r.json()['id']}", headers=auth_headers)


@pytest.fixture
def stub(monkeypatch):
    """换上桩模型，返回 {llm, params}：params 是实际传给 build_llm 的覆盖参数。"""
    state = {"llm": RecordingModel(script=[("text", "收到")], seen=[]), "params": None}

    def _build(_model, params=None):
        state["params"] = params
        return state["llm"]

    monkeypatch.setattr(prompt_debug, "build_llm", _build)
    return state


def _ask(client, headers, model_id: int, **body):
    return client.post(URL, headers=headers, json={"content": "你是助手", "model_id": model_id, "message": "你好", **body})


def _events(resp) -> list[dict]:
    assert resp.status_code == 200, resp.text
    return [json.loads(part[6:]) for part in resp.text.split("\n\n") if part.startswith("data: ")]


def test_unsaved_prompt_is_rendered_and_sent_with_history(client, auth_headers, model, stub):
    events = _events(_ask(
        client, auth_headers, model["id"], content="你是{{role}}，用{{tone}}的语气", values={"role": "客服"},
        variables=[{"name": "role", "required": True}, {"name": "tone", "default": "友好"}], params={"temperature": 0.2},
        history=[{"role": "user", "content": "在吗"}, {"role": "assistant", "content": "在的"}]))
    assert events[0]["type"] == "prompt" and events[0]["system_prompt"] == "你是客服，用友好的语气" and events[0]["history_count"] == 2
    assert "".join(e["content"] for e in events if e["type"] == "delta") == "收到"
    [sent] = stub["llm"].seen
    assert [(type(m), m.content) for m in sent] == [(SystemMessage, "你是客服，用友好的语气"), (HumanMessage, "在吗"), (AIMessage, "在的"), (HumanMessage, "你好")]
    assert stub["params"] == {"temperature": 0.2}


def test_done_carries_usage_time_and_cost(client, auth_headers, model, stub):
    done = _events(_ask(client, auth_headers, model["id"]))[-1]
    assert done["type"] == "done" and done["finished_reason"] == "completed" and "run_id" not in done
    assert done["usage"] == {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12}
    m = done["metrics"]
    assert m["cost"] == pytest.approx(0.000014) and m["model_name"] == model["name"] and m["latency_ms"] >= m["first_token_ms"] >= 0


def test_leaves_no_run_or_conversation_only_call_log(client, auth_headers, model, stub):
    """D-05：调试台不建会话、不建运行记录，花掉的 token 靠模型调用日志追溯，用途记成"调试"。"""
    db = SessionLocal()
    try:
        before = db.query(Run).count(), db.query(Conversation).count()
        _events(_ask(client, auth_headers, model["id"]))
        assert (db.query(Run).count(), db.query(Conversation).count()) == before
        [call] = db.query(LlmCall).filter(LlmCall.model_id == model["id"]).all()
        assert (call.purpose, call.run_id, call.status) == ("debug", None, "success")
    finally:
        db.close()


def test_upstream_failure_becomes_error_event_without_leaking(client, auth_headers, model, stub):
    stub["llm"] = BrokenModel(script=[("text", "x")])
    events = _events(_ask(client, auth_headers, model["id"]))
    assert events[-1]["type"] == "error" and events[-1]["finished_reason"] == "error"
    assert "10.0.0.8" not in json.dumps(events, ensure_ascii=False)


@pytest.mark.parametrize("body,text", [
    ({"content": "你是{{role}}"}, "未声明的变量：role"),
    ({"content": "你是{{role}}", "variables": [{"name": "role", "required": True}]}, "缺少必填变量：role"),
    ({"message": "   "}, "消息不能为空"),
    ({"content": "{{a}}", "variables": [{"name": "a"}], "values": {"a": "长" * (prompt_debug.MAX_PROMPT_CHARS + 1)}}, "超过上限"),
])
def test_bad_prompt_is_rejected_before_calling_model(client, auth_headers, model, stub, body, text):
    r = _ask(client, auth_headers, model["id"], **body)
    assert r.status_code == 400 and text in r.json()["detail"]
    assert stub["llm"].seen == []


@pytest.mark.parametrize("body", [
    {"content": ""}, {"message": ""}, {"params": {"temperature": 3}}, {"params": {"seed": 1}},
    {"variables": [{"name": "a"}, {"name": "a"}]}, {"history": [{"role": "system", "content": "x"}]},
    {"history": [{"role": "user", "content": "x"}] * (DEBUG_HISTORY_MAX_ITEMS + 1)},
    {"history": [{"role": "user", "content": "x" * (DEBUG_HISTORY_MAX_CHARS + 1)}]},
])
def test_malformed_request_is_422(client, auth_headers, model, stub, body):
    assert _ask(client, auth_headers, model["id"], **body).status_code == 422


def test_disabled_or_missing_model_is_rejected(client, auth_headers, model, stub):
    assert client.post(f"/api/v1/models/{model['id']}/toggle", headers=auth_headers).status_code == 200
    for model_id in (model["id"], 99999999):
        r = _ask(client, auth_headers, model_id)
        assert r.status_code == 400 and r.json()["detail"] == "模型不可用"


def test_only_admin_and_developer(client, caller_headers, developer_headers, model, stub):
    assert _ask(client, caller_headers, model["id"]).status_code == 403
    assert _events(_ask(client, developer_headers, model["id"]))[-1]["type"] == "done"
