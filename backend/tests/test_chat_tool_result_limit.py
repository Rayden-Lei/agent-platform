"""工具结果下发长度的配置化（docs/15 CH-12）：对话路径按 CHAT_TOOL_RESULT_MAX_CHARS 截断、
调试路径仍按 DEBUG_TOOL_RESULT_CHARS（4000）、配置越界启动即报错。

模型与工具链路全用桩（tests/fakes）：走真实的执行器与 SSE 序列化，但不发任何网络请求。
"""
import json
import uuid
from pathlib import Path

import pytest
from langchain_core.messages import HumanMessage
from langchain_core.tools import tool
from pydantic import ValidationError

from app.config import Settings, settings
from app.core.limits import TOOL_RESULT_STORE_CHARS
from app.db.models import Message
from app.db.session import SessionLocal
from app.services import chat_service
from app.services.chat_runner import DEBUG_TOOL_RESULT_CHARS
from tests.fakes import FAKE_MODEL, ScriptedModel

# 6000 字符：同时超过调试路径的 4000 与默认对话口径的 1000，两条路径都能看出"截到了哪里"
LONG_TEXT = "结果" * 3000


def _uid() -> str:
    return uuid.uuid4().hex[:6]


@pytest.fixture
def model(client, auth_headers):
    r = client.post("/api/v1/models", headers=auth_headers, json={
        "name": "pytest-tool-limit-model-" + _uid(), "provider": "openai", "api_base": "https://example.com/v1",
        "api_key": "sk-test", "model_name": "m", "default_params": {},
    })
    assert r.status_code == 200, r.text
    yield r.json()
    client.delete(f"/api/v1/models/{r.json()['id']}", headers=auth_headers)


@pytest.fixture
def agent(client, auth_headers, model):
    r = client.post("/api/v1/agents", headers=auth_headers, json={
        "name": "pytest-tool-limit-" + _uid(), "description": "", "system_prompt": "测试", "model_id": model["id"],
        "params": {}, "kb_ids": [], "tool_ids": [],
    })
    assert r.status_code == 200, r.text
    yield r.json()
    client.delete(f"/api/v1/agents/{r.json()['id']}", headers=auth_headers)


def _events(response) -> list[dict]:
    return [json.loads(line[len("data: "):]) for line in response.text.splitlines() if line.startswith("data: ")]


def _big_tool():
    @tool
    def big_result() -> str:
        """返回一段长文本，用于验证工具结果的下发截断长度。"""
        return LONG_TEXT

    return big_result


def _context(tools: list, message_text: str) -> chat_service.ChatContext:
    """一轮"先调工具、再回答"的桩上下文；每次构建都新建 ScriptedModel（桩的脚本用一次就前进一格）。"""
    return chat_service.ChatContext(model=FAKE_MODEL, llm=ScriptedModel(script=[("tool", "big_result"), ("text", "好了")]),
                                    tools=tools, system_prompt="", citations=[],
                                    history_messages=[HumanMessage(content=message_text)])


def test_conversation_tool_result_honours_configured_limit(client, auth_headers, agent, monkeypatch):
    """对话路径按配置截断：200 字基本看不出工具返回了什么，默认放宽到 1000，仍可调小。"""
    monkeypatch.setattr(settings, "CHAT_TOOL_RESULT_MAX_CHARS", 320)
    big = _big_tool()
    monkeypatch.setattr(chat_service, "build_chat_context",
                        lambda db, agent_id, message_text, conversation_id, role=None, **_: _context([big], message_text))
    assert client.post(f"/api/v1/agents/{agent['id']}/publish", headers=auth_headers).status_code == 200
    events = _events(client.post(f"/api/v1/agents/{agent['id']}/chat", headers=auth_headers, json={"message": "调个大工具"}))
    tool_result = next(e for e in events if e["type"] == "tool_result")
    assert tool_result["content"] == LONG_TEXT[:320]
    assert len(tool_result["content"]) == 320

    # 落库口径不受这个配置影响：LONG_TEXT 只有 6000 字，低于 STORE（8000），库里应存全文
    done = events[-1]
    db = SessionLocal()
    try:
        answer = db.query(Message).filter(Message.conversation_id == done["conversation_id"], Message.role == "assistant").one()
        assert answer.tool_calls[0]["result"] == LONG_TEXT
        assert len(answer.tool_calls[0]["result"]) < TOOL_RESULT_STORE_CHARS
    finally:
        db.close()


def test_debug_path_keeps_its_own_4000_limit(client, auth_headers, agent, monkeypatch):
    """调试路径不跟对话配置走：装配页要看完整结果，固定 4000；把对话配置调到 300 也不影响它。"""
    monkeypatch.setattr(settings, "CHAT_TOOL_RESULT_MAX_CHARS", 300)
    big = _big_tool()
    monkeypatch.setattr(chat_service, "build_debug_context", lambda db, turn: _context([big], turn.message))
    r = client.post(f"/api/v1/agents/{agent['id']}/debug-chat", headers=auth_headers,
                    json={"message": "调个大工具", "config_source": "draft"})
    assert r.status_code == 200, r.text
    tool_result = next(e for e in _events(r) if e["type"] == "tool_result")
    assert DEBUG_TOOL_RESULT_CHARS == 4000
    assert tool_result["content"] == LONG_TEXT[:DEBUG_TOOL_RESULT_CHARS]
    assert len(tool_result["content"]) == DEBUG_TOOL_RESULT_CHARS


@pytest.mark.parametrize("value", [99, TOOL_RESULT_STORE_CHARS + 1])
def test_out_of_range_rejected_at_startup(value):
    """100～8000：低于 100 等于没放开，高于落库口径会让展示内容比库里保存的还长。构造 Settings 时就报错。"""
    with pytest.raises(ValidationError) as exc:
        Settings(CHAT_TOOL_RESULT_MAX_CHARS=value)
    assert "CHAT_TOOL_RESULT_MAX_CHARS" in str(exc.value)
    assert str(value) in str(exc.value)


@pytest.mark.parametrize("value", [100, TOOL_RESULT_STORE_CHARS])
def test_boundaries_accepted(value):
    assert Settings(CHAT_TOOL_RESULT_MAX_CHARS=value).CHAT_TOOL_RESULT_MAX_CHARS == value


def test_default_is_1000_and_env_example_documents_it():
    """.env.example 必须写清含义、默认值与取值范围；不配置时的默认值是 1000（原先写死 200）。"""
    assert Settings().CHAT_TOOL_RESULT_MAX_CHARS == 1000
    text_ = (Path(__file__).resolve().parents[1] / ".env.example").read_text(encoding="utf-8")
    assert "CHAT_TOOL_RESULT_MAX_CHARS" in text_
    assert "不配时为 1000" in text_
    assert "100～8000" in text_
