"""备用模型自动切换（docs/15 RS-03，FR-086，D-37 选 A）。

验收口径：主模型在第一个字出来之前就失败、且换模型可能有用（连接、超时、429、5xx、熔断中）时切到备用重来一次；
401 / 400 是配置写错了，不切；已经吐字了不切（会拼出两段回答）；只切一次。运行记录记实际回答的模型，成本按它算。

模型一律换成桩（按模型 id 决定答什么、抛什么），不发网络请求。
"""
import json
import uuid

import httpx
import openai
import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult

from app.config import settings
from app.db.models import Run
from app.db.session import SessionLocal
from app.model_gateway import breaker, gateway
from tests.conftest import publish_workflow
from tests.fakes import builtin_tool_id

_REQUEST = httpx.Request("POST", "http://upstream.test/v1/chat/completions")


def _conn_error() -> Exception:
    return openai.APIConnectionError(request=_REQUEST)


def _status_error(code: int) -> Exception:
    return openai.APIStatusError(f"http {code}", response=httpx.Response(code, request=_REQUEST), body=None)


class StubModel(BaseChatModel):
    """按脚本逐次响应的桩：每次调用取 script 的下一项（用完停在最后一项）。
    字符串 = 回答；异常 = 抛出；("half", 文本, 异常) = 吐了一段再断；("tool",) = 要求调一次 current_time。"""

    script: list
    calls: int = 0

    def _next(self):
        step = self.script[min(self.calls, len(self.script) - 1)]
        self.calls += 1
        return step

    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        step = self._next()
        usage = {"input_tokens": 1_000_000, "output_tokens": 0, "total_tokens": 1_000_000}
        if isinstance(step, Exception):
            raise step
        if step == ("tool",):
            call = {"name": "current_time", "args": "{}", "id": "call_" + uuid.uuid4().hex[:8], "index": 0}
            yield ChatGenerationChunk(message=AIMessageChunk(content="", tool_call_chunks=[call], usage_metadata=usage))
            return
        if isinstance(step, tuple):
            yield ChatGenerationChunk(message=AIMessageChunk(content=step[1]))
            raise step[2]
        yield ChatGenerationChunk(message=AIMessageChunk(content=step, usage_metadata=usage))

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        step = self._next()
        if isinstance(step, Exception):
            raise step
        usage = {"input_tokens": 1_000_000, "output_tokens": 0, "total_tokens": 1_000_000}
        if step == ("tool",):
            message = AIMessage(content="", tool_calls=[{"name": "current_time", "args": {}, "id": "call_" + uuid.uuid4().hex[:8]}], usage_metadata=usage)
        else:
            message = AIMessage(content=step, usage_metadata=usage)
        return ChatResult(generations=[ChatGeneration(message=message)])

    def bind_tools(self, tools, **kwargs):
        return self

    @property
    def _llm_type(self) -> str:
        return "pytest-fallback-stub"


@pytest.fixture(autouse=True)
def clean_breaker(monkeypatch):
    monkeypatch.setattr(settings, "MODEL_BREAKER_FAIL_THRESHOLD", 5)
    breaker.reset()
    gateway.reset_llm_cache()
    yield
    breaker.reset()
    gateway.reset_llm_cache()


@pytest.fixture
def stubs(monkeypatch) -> dict[int, StubModel]:
    """模型 id → 桩。build_llm 照常走（含缓存与参数合并），只把真正构造上游客户端那一步换掉。"""
    table: dict[int, StubModel] = {}
    monkeypatch.setattr(gateway, "_new_llm", lambda model, params: table[model.id])
    return table


@pytest.fixture
def world(client, auth_headers):
    """主模型（备用指向另一个）+ 绑主模型的已发布智能体；用完按外键方向清掉。"""
    made: dict = {"agents": [], "models": [], "workflows": []}

    def model(name: str, **extra) -> dict:
        r = client.post("/api/v1/models", headers=auth_headers, json={
            "name": f"pytest-fb-{name}-{uuid.uuid4().hex[:6]}", "provider": "openai", "api_base": "http://upstream.test/v1",
            "api_key": "sk-test", "model_name": "x", "default_params": {}, **extra})
        assert r.status_code == 200, r.text
        made["models"].append(r.json()["id"])
        return r.json()

    backup = model("backup", price_input=2, price_output=0)
    primary = model("primary", price_input=100, price_output=0, fallback_model_id=backup["id"])
    agent = client.post("/api/v1/agents", headers=auth_headers, json={
        "name": "pytest-fb-" + uuid.uuid4().hex[:6], "system_prompt": "你是助手", "model_id": primary["id"]}).json()
    made["agents"].append(agent["id"])
    assert client.post(f"/api/v1/agents/{agent['id']}/publish", headers=auth_headers).status_code == 200
    yield {"primary": primary, "backup": backup, "agent": agent, "model": model, "made": made}
    for wid in made["workflows"]:
        client.delete(f"/api/v1/workflows/{wid}", headers=auth_headers)
    for aid in made["agents"]:
        client.delete(f"/api/v1/agents/{aid}", headers=auth_headers)
    for mid in reversed(made["models"]):
        client.delete(f"/api/v1/models/{mid}", headers=auth_headers)


def _events(response) -> list[dict]:
    assert response.status_code == 200, response.text
    return [json.loads(line[6:]) for line in response.text.split("\n") if line.startswith("data: ")]


def _chat(client, headers, world) -> list[dict]:
    return _events(client.post(f"/api/v1/agents/{world['agent']['id']}/chat", headers=headers, json={"message": "你好"}))


def _last_run(**conditions) -> Run:
    db = SessionLocal()
    try:
        run = db.query(Run).filter_by(**conditions).order_by(Run.id.desc()).first()
        db.expunge_all()
        return run
    finally:
        db.close()


def _update(client, headers, model: dict, **changes):
    keys = ("name", "provider", "api_base", "model_name", "default_params", "price_input", "price_output", "capabilities", "context_window", "fallback_model_id")
    return client.put(f"/api/v1/models/{model['id']}", headers=headers, json={**{k: model[k] for k in keys}, **changes})


def _disable(client, headers, model_id: int) -> None:
    r = client.post(f"/api/v1/models/{model_id}/toggle", headers=headers)
    assert r.status_code == 200 and r.json()["is_enabled"] is False, r.text


# --------------------------------------------------------------------------- 什么时候切

@pytest.mark.parametrize("error", [_conn_error(), _status_error(429), _status_error(503), TimeoutError("超时")], ids=["连接失败", "限流", "5xx", "超时"])
def test_switches_before_the_first_word_and_bills_the_model_that_answered(client, auth_headers, world, stubs, error):
    primary, backup = world["primary"], world["backup"]
    stubs[primary["id"]], stubs[backup["id"]] = StubModel(script=[error]), StubModel(script=["备用的回答"])
    events = _chat(client, auth_headers, world)
    done = events[-1]
    assert done["type"] == "done"
    assert "".join(e["content"] for e in events if e["type"] == "delta") == "备用的回答"
    assert (done["model_id"], done["fallback_from_model_id"]) == (backup["id"], primary["id"])
    detail = client.get(f"/api/v1/runs/{done['run_id']}", headers=auth_headers).json()
    assert (detail["status"], detail["model_id"], detail["fallback_from_model_id"]) == ("success", backup["id"], primary["id"])
    assert (detail["model_name"], detail["fallback_from_model_name"]) == (backup["name"], primary["name"])
    assert detail["cost"] == 2.0  # 一百万 token × 备用的单价 2，不是主模型的 100


def test_open_breaker_goes_straight_to_the_fallback(client, auth_headers, world, stubs):
    primary, backup = world["primary"], world["backup"]
    stubs[primary["id"]], stubs[backup["id"]] = StubModel(script=["主模型的回答"]), StubModel(script=["备用的回答"])
    for _ in range(settings.MODEL_BREAKER_FAIL_THRESHOLD):
        breaker.record_failure(primary["id"], primary["name"], _conn_error())
    assert _chat(client, auth_headers, world)[-1]["fallback_from_model_id"] == primary["id"]
    assert stubs[primary["id"]].calls == 0  # 熔断期内不再打扰主模型


def test_healthy_primary_never_touches_the_fallback(client, auth_headers, world, stubs):
    stubs[world["primary"]["id"]], stubs[world["backup"]["id"]] = StubModel(script=["主模型的回答"]), StubModel(script=["备用的回答"])
    done = _chat(client, auth_headers, world)[-1]
    assert "fallback_from_model_id" not in done and stubs[world["backup"]["id"]].calls == 0
    run = _last_run(agent_id=world["agent"]["id"])
    assert (run.model_id, run.fallback_from_model_id) == (world["primary"]["id"], None)


# --------------------------------------------------------------------------- 什么时候不切

@pytest.mark.parametrize("code", [400, 401, 404])
def test_configuration_errors_are_not_papered_over(client, auth_headers, world, stubs, code):
    stubs[world["primary"]["id"]], stubs[world["backup"]["id"]] = StubModel(script=[_status_error(code)]), StubModel(script=["备用的回答"])
    assert _chat(client, auth_headers, world)[-1]["type"] == "error"
    assert stubs[world["backup"]["id"]].calls == 0
    assert _last_run(agent_id=world["agent"]["id"]).fallback_from_model_id is None


def test_no_switch_once_the_answer_has_started(client, auth_headers, world, stubs):
    """说到一半断了：换模型接着说会拼出两段回答，按失败结束，已说的留着。"""
    stubs[world["primary"]["id"]] = StubModel(script=[("half", "说到一半", _conn_error())])
    stubs[world["backup"]["id"]] = StubModel(script=["备用的回答"])
    events = _chat(client, auth_headers, world)
    assert events[-1]["type"] == "error" and stubs[world["backup"]["id"]].calls == 0
    assert "".join(e["content"] for e in events if e["type"] == "delta") == "说到一半"


def test_switches_only_once(client, auth_headers, world, stubs):
    """备用也挂了：以备用的错误结束，不再顺着备用的备用往下找，也不回头再试主模型。"""
    third = world["model"]("third")
    assert _update(client, auth_headers, world["backup"], fallback_model_id=third["id"]).status_code == 200
    stubs.update({world["primary"]["id"]: StubModel(script=[_conn_error()]), world["backup"]["id"]: StubModel(script=[_status_error(500)]),
                  third["id"]: StubModel(script=["第三个的回答"])})
    assert _chat(client, auth_headers, world)[-1]["type"] == "error"
    assert [stubs[world["primary"]["id"]].calls, stubs[world["backup"]["id"]].calls, stubs[third["id"]].calls] == [1, 1, 0]
    run = _last_run(agent_id=world["agent"]["id"])
    assert (run.status, run.model_id, run.fallback_from_model_id) == ("failed", world["backup"]["id"], world["primary"]["id"])


def test_disabled_fallback_is_ignored(client, auth_headers, world, stubs):
    _disable(client, auth_headers, world["backup"]["id"])
    stubs[world["primary"]["id"]], stubs[world["backup"]["id"]] = StubModel(script=[_conn_error()]), StubModel(script=["备用的回答"])
    assert _chat(client, auth_headers, world)[-1]["type"] == "error" and stubs[world["backup"]["id"]].calls == 0


def test_model_chat_tells_the_truth_about_the_chosen_model(client, auth_headers, world, stubs):
    """模型对话是"试这个模型"的入口：它挂了就该看到它挂了，不能由别的模型替答。"""
    stubs[world["primary"]["id"]], stubs[world["backup"]["id"]] = StubModel(script=[_conn_error()]), StubModel(script=["备用的回答"])
    events = _events(client.post(f"/api/v1/models/{world['primary']['id']}/chat", headers=auth_headers, json={"message": "你好"}))
    assert events[-1]["type"] == "error" and stubs[world["backup"]["id"]].calls == 0


def test_debug_panel_shows_the_model_that_answered(client, auth_headers, world, stubs):
    stubs[world["primary"]["id"]], stubs[world["backup"]["id"]] = StubModel(script=[_conn_error()]), StubModel(script=["备用的回答"])
    done = _events(client.post(f"/api/v1/agents/{world['agent']['id']}/debug-chat", headers=auth_headers, json={"message": "你好", "config_source": "live"}))[-1]
    assert done["metrics"]["model_id"] == world["backup"]["id"] and done["metrics"]["cost"] == 2.0
    assert done["fallback_from_model_id"] == world["primary"]["id"]


# --------------------------------------------------------------------------- 工作流的智能体节点

def _run_workflow(client, headers, world, tool_ids: list[int] | None = None) -> dict:
    graph = {"nodes": [{"id": "s", "type": "start", "config": {"variables": [{"name": "input", "type": "text", "description": ""}]}},
                       {"id": "a", "type": "agent", "config": {"agent_id": world["agent"]["id"]}}, {"id": "e", "type": "end", "config": {}}],
             "edges": [{"from": "s", "to": "a"}, {"from": "a", "to": "e"}]}
    wf = client.post("/api/v1/workflows", headers=headers, json={"name": "pytest-fb-wf-" + uuid.uuid4().hex[:6], "description": "", "graph": graph}).json()
    world["made"]["workflows"].append(wf["id"])
    publish_workflow(client, headers, wf["id"])
    r = client.post(f"/api/v1/workflows/{wf['id']}/run", headers=headers, json={"inputs": {"input": "你好"}})
    assert r.status_code == 200, r.text
    return client.get(f"/api/v1/runs/{_last_run(workflow_id=wf['id']).id}", headers=headers).json()


def test_workflow_agent_node_switches_and_bills_the_fallback(client, auth_headers, world, stubs):
    stubs[world["primary"]["id"]], stubs[world["backup"]["id"]] = StubModel(script=[_conn_error()]), StubModel(script=["备用的回答"])
    run = _run_workflow(client, auth_headers, world)
    assert run["status"] == "success" and "备用的回答" in json.dumps(run["output"], ensure_ascii=False)
    assert (run["model_id"], run["fallback_from_model_id"], run["cost"]) == (world["backup"]["id"], world["primary"]["id"], 2.0)


def test_workflow_classifier_node_switches_and_bills_the_fallback(client, auth_headers, world, stubs):
    """问题分类节点与智能体节点共用同一套切换与计费。"""
    stubs[world["primary"]["id"]], stubs[world["backup"]["id"]] = StubModel(script=[_conn_error()]), StubModel(script=["2"])
    config = {"model_id": world["primary"]["id"], "classes": [{"id": "a", "name": "退款"}, {"id": "b", "name": "物流"}]}
    nodes = [{"id": "s", "type": "start", "config": {"variables": [{"name": "input", "type": "text", "description": ""}]}},
             {"id": "k", "type": "classifier", "config": config},
             {"id": "e", "type": "end", "config": {"outputs": [{"name": "category", "ref": "{{k.name}}"}]}}]
    edges = [{"from": "s", "to": "k"}, *({"from": "k", "to": "e", "when": w} for w in ("a", "b", "other"))]
    r = client.post("/api/v1/workflows/test-run", headers=auth_headers, json={"graph": {"nodes": nodes, "edges": edges}, "inputs": {"input": "到哪了"}})
    assert r.status_code == 200 and r.json()["output"] == {"category": "物流"}, r.text
    run = client.get(f"/api/v1/runs/{r.json()['run_id']}", headers=auth_headers).json()
    assert (run["model_id"], run["fallback_from_model_id"], run["cost"]) == (world["backup"]["id"], world["primary"]["id"], 2.0)


@pytest.fixture
def agent_with_tools(client, auth_headers, world):
    """给智能体绑上内置的 current_time（桩要调的就是它），节点才会走工具循环。"""
    agent = client.get(f"/api/v1/agents/{world['agent']['id']}", headers=auth_headers).json()
    keys = ("name", "description", "system_prompt", "model_id", "params", "kb_ids", "skill_ids", "chat_config")
    r = client.put(f"/api/v1/agents/{agent['id']}", headers=auth_headers, json={
        **{k: agent[k] for k in keys}, "tool_ids": [builtin_tool_id(client, auth_headers)], "expected_updated_at": agent["updated_at"]})
    assert r.status_code == 200, r.text
    assert client.post(f"/api/v1/agents/{agent['id']}/publish", headers=auth_headers).status_code == 200


def test_workflow_node_with_tools_switches_when_the_first_call_fails(client, auth_headers, world, stubs, agent_with_tools):
    stubs[world["primary"]["id"]], stubs[world["backup"]["id"]] = StubModel(script=[_conn_error()]), StubModel(script=[("tool",), "备用的回答"])
    assert _run_workflow(client, auth_headers, world)["status"] == "success"


def test_workflow_node_does_not_rerun_tools_on_another_model(client, auth_headers, world, stubs, agent_with_tools):
    """主模型已经调过一次工具才断：换模型重来会把工具再执行一遍（可能是下单、发消息），按失败结束。"""
    stubs[world["primary"]["id"]], stubs[world["backup"]["id"]] = StubModel(script=[("tool",), _conn_error()]), StubModel(script=["备用的回答"])
    run = _run_workflow(client, auth_headers, world)
    assert run["status"] == "failed" and stubs[world["primary"]["id"]].calls == 2 and stubs[world["backup"]["id"]].calls == 0


# --------------------------------------------------------------------------- 配置校验

def test_fallback_must_be_another_enabled_model(client, auth_headers, world):
    primary, backup = world["primary"], world["backup"]
    assert primary["fallback_model_name"] == backup["name"]
    r = _update(client, auth_headers, primary, fallback_model_id=primary["id"])
    assert r.status_code == 400 and r.json()["detail"] == "备用模型不能是自己"
    assert _update(client, auth_headers, primary, fallback_model_id=999999999).status_code == 400
    # 互为备用允许：运行时只切一次
    assert _update(client, auth_headers, backup, fallback_model_id=primary["id"]).status_code == 200
    off = world["model"]("off")
    _disable(client, auth_headers, off["id"])
    r = _update(client, auth_headers, primary, fallback_model_id=off["id"])
    assert r.status_code == 400 and "已停用" in r.json()["detail"]


def test_other_fields_can_be_saved_while_the_fallback_is_disabled(client, auth_headers, world):
    _disable(client, auth_headers, world["backup"]["id"])
    r = _update(client, auth_headers, world["primary"], price_input=9)
    assert r.status_code == 200 and r.json()["fallback_model_id"] == world["backup"]["id"]


def test_deleting_the_fallback_clears_the_pointer(client, auth_headers, world):
    assert client.delete(f"/api/v1/models/{world['backup']['id']}", headers=auth_headers).status_code == 200
    detail = client.get(f"/api/v1/models/{world['primary']['id']}", headers=auth_headers).json()
    assert (detail["fallback_model_id"], detail["fallback_model_name"]) == (None, None)
