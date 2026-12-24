"""工作流智能体节点带上智能体的知识库、技能与工具（docs/15 WF-14 的智能体部分），以及对话的零命中约束（AG-07 / D-20）。

2026-12-06 前智能体节点只拿系统提示词调一次模型：同一个智能体在对话里能依据知识库、调工具作答，
放进工作流就全都不生效，而且不报错 —— 节点照样 success，只是答案凭空编出来。
零命中：绑了知识库却一条没检索到时，此前系统提示里什么都不加，模型按自己的知识作答（在说明书这类库上就是编造）。

不发真实模型请求、不碰向量服务：线上配置、模型、检索都换成桩，直接编译图执行（run_id=None 不落运行记录）。
"""
from __future__ import annotations

import uuid

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from app.db.session import SessionLocal
from app.model_gateway import breaker
from app.runtime.agent_config import AgentRunConfig, normalize_chat_config
from app.runtime.retrieval import NO_HIT_NOTICE, Retrieval
from app.services import chat_service
from app.tools import executor
from app.workflow import engine
from app.workflow.engine import build_workflow
from tests.fakes import FAKE_MODEL, ScriptedModel, ToolLoopModel, builtin_tool_id

START = {"id": "s", "type": "start", "config": {"variables": [{"name": "input", "type": "text", "description": ""}]}}
GRAPH = {
    "nodes": [START, {"id": "a", "type": "agent", "config": {"agent_id": 1}}, {"id": "e", "type": "end", "config": {}}],
    "edges": [{"from": "s", "to": "a"}, {"from": "a", "to": "e"}],
}
CITATION = {"kb_id": 7, "chunk_id": 70, "doc_name": "售后政策.pdf", "content": "退货期限为签收后 7 天", "score": 0.9}


class CapturingModel(BaseChatModel):
    """记下收到的消息、回一句固定答案的桩（不支持工具：没绑工具的节点不该走工具循环）。"""

    seen: list = []

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        type(self).seen = list(messages)
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="按片段作答"))])

    @property
    def _llm_type(self) -> str:
        return "pytest-capturing"


def _live(**overrides) -> AgentRunConfig:
    base = dict(agent_id=1, version=1, name="售后助手", description=None, system_prompt="你是售后助手", model_id=1,
                params={}, kb_ids=[], tool_ids=[], skill_ids=[], chat_config=normalize_chat_config({}))
    return AgentRunConfig(**{**base, **overrides})


@pytest.fixture
def stub_agent(monkeypatch):
    """把线上配置、模型与模型构造换成桩；返回设置线上配置的函数。"""
    state: dict = {"live": _live()}
    monkeypatch.setattr(engine, "resolve_live_config", lambda db, agent_id: state["live"])
    monkeypatch.setattr(engine, "usable_model", lambda db, model_id: FAKE_MODEL)
    CapturingModel.seen = []
    monkeypatch.setattr(engine, "build_llm", lambda model, params=None: CapturingModel())

    def _set(**overrides):
        state["live"] = _live(**overrides)

    return _set


def _run(role: str | None = "developer") -> dict:
    graph = build_workflow(GRAPH, role=role)
    return graph.invoke({"input": "多久可以退货？", "steps": []}, {"configurable": {"thread_id": "agent-node-" + uuid.uuid4().hex[:12]}})


def _system_prompt() -> str:
    return CapturingModel.seen[0].content


def test_agent_node_puts_kb_citations_into_system_prompt(stub_agent, monkeypatch):
    """绑了知识库：以节点输入为查询、按触发者角色检索，命中片段带编号进系统提示。此前完全不检索。"""
    calls: list = []

    def _fake_retrieve_all(kb_ids, queries, role, kb_names=None, kb_scope=None):
        calls.append((kb_ids, queries, role))
        return Retrieval([CITATION], 0, None, [], [])

    monkeypatch.setattr(engine, "retrieve_all", _fake_retrieve_all)
    stub_agent(kb_ids=[7])
    result = _run(role="developer")
    assert calls == [([7], ["多久可以退货？"], "developer")]
    assert _system_prompt().startswith("你是售后助手")
    assert "【参考片段】" in _system_prompt() and "[1] 退货期限为签收后 7 天" in _system_prompt()
    assert result["output"] == "按片段作答"


def test_agent_node_zero_hit_adds_no_hit_notice(stub_agent, monkeypatch):
    """绑了知识库但零命中：注入"未命中"约束，仍调模型（D-20 选 A），不能让模型自由发挥。"""
    monkeypatch.setattr(engine, "retrieve_all", lambda *a, **k: Retrieval([], 0, None, [], []))
    stub_agent(kb_ids=[7])
    _run()
    assert NO_HIT_NOTICE in _system_prompt()
    assert "【参考片段】" not in _system_prompt()


def test_agent_node_without_kb_does_not_retrieve(stub_agent, monkeypatch):
    """没绑知识库：不检索、系统提示原样，也不走工具循环（CapturingModel 不支持 bind_tools，走了会报错）。"""
    monkeypatch.setattr(engine, "retrieve_all", lambda *a, **k: pytest.fail("没绑知识库不应检索"))
    _run()
    assert _system_prompt() == "你是售后助手"


def test_agent_node_with_tools_runs_tool_loop_and_sums_usage(client, auth_headers, stub_agent, monkeypatch):
    """绑了工具：走与对话相同的工具循环，模型先调工具再作答；用量是这一节点里两次模型调用之和（12 + 22）。"""
    scripted = ScriptedModel(script=[("tool", "current_time"), ("text", "现在可以退货")])
    monkeypatch.setattr(engine, "build_llm", lambda model, params=None: scripted)
    stub_agent(tool_ids=[builtin_tool_id(client, auth_headers)])
    result = _run()
    assert result["output"] == "现在可以退货"
    assert scripted.calls == 2
    assert result["usage_by_model"][str(FAKE_MODEL.id)]["total_tokens"] == 34


def test_agent_node_can_call_http_tools(client, auth_headers, stub_agent, monkeypatch):
    """节点是同步执行的，而 HTTP / MCP / 内置工具的实现是异步的：此前模型一要调它们就报
    "StructuredTool does not support sync invocation"，整个节点失败（对话里正常，因为对话走异步）。"""
    called: list = []

    async def _fake_http(tool, args):
        called.append((tool.name, args))
        return {"result": "已签收"}

    monkeypatch.setattr(executor, "_execute_http", _fake_http)
    name = "pytest_node_http_" + uuid.uuid4().hex[:6]
    tool = client.post("/api/v1/tools", headers=auth_headers, json={
        "name": name, "description": "查物流", "type": "http", "config": {"url": "http://upstream.test/x", "method": "GET", "allowed_hosts": ["upstream.test"]}}).json()
    monkeypatch.setattr(engine, "build_llm", lambda model, params=None: ScriptedModel(script=[("tool", name), ("text", "您的包裹已签收")]))
    stub_agent(tool_ids=[tool["id"]])
    try:
        assert _run()["output"] == "您的包裹已签收" and called == [(name, {})]
    finally:
        client.delete(f"/api/v1/tools/{tool['id']}", headers=auth_headers)


@pytest.mark.parametrize("own,limit", [(None, 2), (3, 3)])
def test_agent_node_tool_loop_over_limit_fails_without_tripping_breaker(client, auth_headers, stub_agent, monkeypatch, own, limit):
    """模型一直要调工具：超过轮数上限按节点失败收尾；这不是模型故障，不能记进熔断。
    上限取智能体自己的对话设置，没设才跟随全局（docs/15 AG-08）。"""
    monkeypatch.setattr(engine, "build_llm", lambda model, params=None: ToolLoopModel())
    monkeypatch.setattr(engine.settings, "TOOL_CALL_MAX_ROUNDS", 2)
    monkeypatch.setattr(breaker, "record_failure", lambda *a, **k: pytest.fail("轮数超限不应计入模型熔断"))
    stub_agent(tool_ids=[builtin_tool_id(client, auth_headers)], chat_config=normalize_chat_config({"max_tool_iterations": own}))
    with pytest.raises(ValueError, match=f"工具调用超过 {limit} 轮上限"):
        _run()


# ---------- 对话链路的零命中约束（与工作流同一份文本，runtime.retrieval.kb_context_block） ----------

@pytest.mark.parametrize("citations,expected,absent", [([], NO_HIT_NOTICE, "【参考片段】"), ([CITATION], "【参考片段】", NO_HIT_NOTICE)])
def test_chat_context_adds_no_hit_notice_only_when_zero_hit(monkeypatch, citations, expected, absent):
    monkeypatch.setattr(chat_service, "usable_model", lambda db, model_id: FAKE_MODEL)
    monkeypatch.setattr(chat_service, "build_llm", lambda model, params=None: object())
    monkeypatch.setattr(chat_service, "retrieve_all", lambda *a, **k: Retrieval(citations, 0, None, [], []))
    db = SessionLocal()
    try:
        ctx = chat_service._context_from_config(db, _live(kb_ids=[7]), "多久可以退货？", role="admin")
    finally:
        db.close()
    assert expected in ctx.system_prompt and absent not in ctx.system_prompt


def test_chat_context_without_kb_has_no_retrieval_notice(monkeypatch):
    """没绑知识库的智能体不加任何检索相关文本（零命中约束只针对"绑了却没检索到"）。"""
    monkeypatch.setattr(chat_service, "usable_model", lambda db, model_id: FAKE_MODEL)
    monkeypatch.setattr(chat_service, "build_llm", lambda model, params=None: object())
    monkeypatch.setattr(chat_service, "retrieve_all", lambda *a, **k: pytest.fail("没绑知识库不应检索"))
    db = SessionLocal()
    try:
        ctx = chat_service._context_from_config(db, _live(), "你好", role="admin")
    finally:
        db.close()
    assert ctx.system_prompt == "你是售后助手"
