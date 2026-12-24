"""工作流节点的失败处理（docs/15 WF-10）：重试、超时、失败后的三种处理，以及每次尝试各一条节点日志。

覆盖：
1. 可重试异常重试到成功：每次尝试各一条日志（attempt 1 failed、attempt 2 success），运行成功；
2. 重试耗尽 + fail：整条运行失败；+ default：下游拿到默认输出、该次日志 exception、运行成功；
3. 失败分支：走失败分支、普通分支不走、节点输出带 error；校验与完整性检查不误报；
4. 不可重试异常（代码节点执行错误、BizError 4xx）不重试；
5. 重试等待期间取消：立刻停止且不再新增节点日志；取消与审核中断不被包装器吞掉；
6. http 节点 timeout_s 生效（替身上游记录实际传入的超时）；
7. 校验：越界 / 类型不对 / default 缺 default_output / error 边出现在非 branch 节点 /
   两条失败分支 / 并行分支内用 branch 都是结构错误；没有 error_handling 的图行为不变。
"""
import json
import threading
import time
import uuid
from contextlib import contextmanager

import httpx
import pytest
from langgraph.checkpoint.memory import MemorySaver
from langgraph.errors import GraphInterrupt

from app.core import outbound
from app.core.exceptions import BizError
from app.db.models import Run, RunNode, User
from app.db.session import SessionLocal
from app.services import run_service
from app.services.dialog_access import UNRESTRICTED
from app.workflow import cancel, error_policy
from app.workflow.engine import build_workflow
from app.workflow.validation import check_graph_completeness, validate_graph
from tests.conftest import publish_workflow
from tests.sandbox_steps import code_step

START = {"id": "s", "type": "start", "config": {"variables": [{"name": "input", "type": "text", "description": ""}]}}


def _node(node_id: str, node_type: str, **config) -> dict:
    return {"id": node_id, "type": node_type, "config": config}


def _edge(src: str, dst: str, when: str | None = None) -> dict:
    return {"from": src, "to": dst, **({"when": when} if when else {})}


def _code(node_id: str, code: str, **config) -> dict:
    return _node(node_id, "code", code=code, **config)


def _http(node_id: str, **config) -> dict:
    return _node(node_id, "http", url="https://api.example.com/x", method="POST",
                 allowed_hosts=["api.example.com"], **config)


class _FakeOutbound:
    """替身上游：按顺序抛出预置异常，用完后返回 200；记下每次调用传入的超时与调用次数。"""

    def __init__(self, failures: list[Exception] | None = None):
        self.failures = list(failures or [])
        self.calls = 0
        self.timeouts: list[float] = []

    def __call__(self, url, *, allowed=None, method="GET", timeout=30, **kwargs):
        self.calls += 1
        self.timeouts.append(timeout)
        if self.failures:
            raise self.failures.pop(0)
        return httpx.Response(200, text="ok", request=httpx.Request(str(method).upper(), url))


def _invoke(graph: dict, run_id: int | None = None, input_value="x") -> dict:
    """直接编译执行（不落运行记录时 run_id 为空）。检查点用内存实现，不给测试库留垃圾。"""
    g = build_workflow(graph, run_id=run_id, checkpointer=MemorySaver())
    return g.invoke({"input": input_value, "steps": []},
                    {"configurable": {"thread_id": "err-test-" + uuid.uuid4().hex[:12]}})


def _log_rows(run_id: int) -> list[dict]:
    db = SessionLocal()
    try:
        rows = db.query(RunNode).filter(RunNode.run_id == run_id).order_by(RunNode.id).all()
        return [{"node_id": r.node_id, "attempt": r.attempt, "status": r.status,
                 "output": (r.output or {}).get("data"), "error": r.error} for r in rows]
    finally:
        db.close()


def _make_run(db) -> Run:
    """直接造一条运行记录（引擎按 run_id 写节点日志；生产代码只走 run_service.create_run）。"""
    owner = db.query(User).filter(User.username == "admin").first()
    run = Run(run_type="workflow", user_id=owner.id, status="running", input={}, output={}, source="ui")
    db.add(run)
    db.commit()
    db.refresh(run)
    return run


def _drop_run(db, run: Run | None) -> None:
    if run is None:
        return
    row = db.get(Run, run.id)
    if row is not None:
        db.delete(row)
        db.commit()


@contextmanager
def _published(client, headers, graph: dict):
    """建工作流 → 发布 → 用完删掉。发布前会跑完整性检查，正好顺带验证失败分支不被误报。"""
    wf = client.post("/api/v1/workflows", headers=headers,
                     json={"name": "pytest-error-handling-" + uuid.uuid4().hex[:6], "description": "", "graph": graph})
    assert wf.status_code == 200, wf.text
    wid = wf.json()["id"]
    try:
        publish_workflow(client, headers, wid)
        yield wid
    finally:
        client.delete(f"/api/v1/workflows/{wid}", headers=headers)


def _run_workflow(client, headers, wid: int) -> dict:
    r = client.post(f"/api/v1/workflows/{wid}/run", headers=headers, json={"inputs": {"input": "x"}})
    assert r.status_code == 200, r.text
    return r.json()


# ---------------------------------------------------------------- 1. 重试到成功

def test_retryable_error_retries_then_succeeds_with_one_log_per_attempt(client, auth_headers, monkeypatch):
    fake = _FakeOutbound([httpx.ConnectError("连接被重置")])
    monkeypatch.setattr(outbound, "request_with_checked_redirects", fake)
    graph = {
        "nodes": [START, _http("h", error_handling={"max_retries": 2, "retry_interval_ms": 0}), _node("e", "end")],
        "edges": [_edge("s", "h"), _edge("h", "e")],
    }
    assert validate_graph(graph) == []
    with _published(client, auth_headers, graph) as wid:
        body = _run_workflow(client, auth_headers, wid)
        assert body["status"] == "success" and body["output"] == "ok"
        rows = _log_rows(body["run_id"])
        # 运行详情接口也带出 attempt（前端节点日志表按它显示"第 N 次"）；工作流删掉后运行记录会级联删，必须先取
        db = SessionLocal()
        try:
            detail = run_service.get_run(db, body["run_id"], UNRESTRICTED)
        finally:
            db.close()
    assert [(r["node_id"], r["attempt"], r["status"]) for r in rows] == [
        ("s", 1, "success"), ("h", 1, "failed"), ("h", 2, "success"), ("e", 1, "success")]
    assert fake.calls == 2
    assert rows[1]["error"] and "连接被重置" in rows[1]["error"]
    assert [n["attempt"] for n in detail["nodes"]] == [1, 1, 2, 1]


# ---------------------------------------------------------------- 2. 重试耗尽

def test_retry_exhausted_with_fail_marks_run_failed(client, auth_headers, monkeypatch):
    fake = _FakeOutbound([httpx.ConnectError("boom")] * 5)
    monkeypatch.setattr(outbound, "request_with_checked_redirects", fake)
    graph = {
        "nodes": [START, _http("h", error_handling={"max_retries": 1, "retry_interval_ms": 0}), _node("e", "end")],
        "edges": [_edge("s", "h"), _edge("h", "e")],
    }
    with _published(client, auth_headers, graph) as wid:
        body = _run_workflow(client, auth_headers, wid)
        assert body["status"] == "failed" and "boom" in body["error"]
        rows = _log_rows(body["run_id"])
    assert [(r["attempt"], r["status"]) for r in rows if r["node_id"] == "h"] == [(1, "failed"), (2, "failed")]
    assert not [r for r in rows if r["node_id"] == "e"], "失败后下游不该执行"
    assert fake.calls == 2


def test_retry_exhausted_with_default_output_continues_run(client, auth_headers, monkeypatch):
    fake = _FakeOutbound([httpx.ConnectError("boom")] * 5)
    monkeypatch.setattr(outbound, "request_with_checked_redirects", fake)
    graph = {
        "nodes": [START, _http("h", error_handling={"max_retries": 1, "retry_interval_ms": 0,
                                                   "on_error": "default", "default_output": {"fallback": True}}),
                  _code("after", "result = input"), _node("e", "end")],
        "edges": [_edge("s", "h"), _edge("h", "after"), _edge("after", "e")],
    }
    with _published(client, auth_headers, graph) as wid:
        body = _run_workflow(client, auth_headers, wid)
        assert body["status"] == "success" and body["output"] == {"fallback": True}
        rows = _log_rows(body["run_id"])
    h_rows = [r for r in rows if r["node_id"] == "h"]
    assert [(r["attempt"], r["status"]) for r in h_rows] == [(1, "failed"), (2, "exception")]
    assert json.loads(h_rows[-1]["output"]) == {"fallback": True} and "boom" in h_rows[-1]["error"]
    # 下游按正常输出引用它：after 拿到的就是 default_output
    assert json.loads([r for r in rows if r["node_id"] == "after"][0]["output"]) == {"fallback": True}


# ---------------------------------------------------------------- 3. 失败分支

def test_branch_routes_to_error_path_and_skips_normal_path(client, auth_headers, monkeypatch):
    fake = _FakeOutbound([httpx.ConnectError("上游不可达")] * 5)
    monkeypatch.setattr(outbound, "request_with_checked_redirects", fake)
    graph = {
        "nodes": [START, _http("h", error_handling={"max_retries": 0, "on_error": "branch"}),
                  _code("ok", "result = 'ok-path'"), _code("err", "result = 'error-path'"), _node("e", "end")],
        "edges": [_edge("s", "h"), _edge("h", "ok"), _edge("h", "err", "error"),
                  _edge("ok", "e"), _edge("err", "e")],
    }
    assert validate_graph(graph) == []
    # 失败分支不能被完整性检查误报成 dangling / unreachable / dead_end
    bad = {"dangling_edge", "unreachable_node", "dead_end"}
    assert [i for i in check_graph_completeness(graph) if i["code"] in bad] == []
    with _published(client, auth_headers, graph) as wid:
        body = _run_workflow(client, auth_headers, wid)
        assert body["status"] == "success" and body["output"] == "error-path"
        assert body["steps"] == [code_step()]
        rows = _log_rows(body["run_id"])
    assert not [r for r in rows if r["node_id"] == "ok"], "普通分支不该被执行"
    h_row = [r for r in rows if r["node_id"] == "h"][0]
    assert h_row["status"] == "exception"
    assert "上游不可达" in json.loads(h_row["output"])["error"]
    assert [r for r in rows if r["node_id"] == "err"][0]["status"] == "success"


def test_branch_node_success_takes_normal_edge(client, auth_headers, monkeypatch):
    """成功走普通出边：失败分支不能抢走正常流程（路由值 ok 只在失败时变成 error）。"""
    fake = _FakeOutbound()
    monkeypatch.setattr(outbound, "request_with_checked_redirects", fake)
    graph = {
        "nodes": [START, _http("h", error_handling={"on_error": "branch"}),
                  _code("ok", "result = 'ok-path'"), _code("err", "result = 'error-path'"), _node("e", "end")],
        "edges": [_edge("s", "h"), _edge("h", "ok"), _edge("h", "err", "error"),
                  _edge("ok", "e"), _edge("err", "e")],
    }
    with _published(client, auth_headers, graph) as wid:
        body = _run_workflow(client, auth_headers, wid)
        assert body["status"] == "success" and body["output"] == "ok-path"
        rows = _log_rows(body["run_id"])
    assert [r["status"] for r in rows if r["node_id"] == "h"] == ["success"]
    assert not [r for r in rows if r["node_id"] == "err"], "失败分支不该被执行"


def test_branch_node_without_normal_edge_ends_flow_on_success(monkeypatch):
    """没画普通出边：成功时流程在这里正常结束（与 _branch_mapping 对没画分支的口径一致）。"""
    monkeypatch.setattr(outbound, "request_with_checked_redirects", _FakeOutbound())
    graph = {
        "nodes": [START, _http("h", error_handling={"on_error": "branch"}), _code("err", "result = 'error-path'")],
        "edges": [_edge("s", "h"), _edge("h", "err", "error")],
    }
    result = _invoke(graph)
    assert result["output"] == "ok" and result["node_routes"] == {"h": "ok"}


def test_test_run_without_run_record_still_applies_default_output(monkeypatch):
    """试运行不建运行记录（run_id 为空）：没有日志行可改，但失败后的处理必须与正式运行一致。

    修复前这里直接抛出：rn_id 恒为 0 被当成"节点还没开始"，on_error=default 在试运行里不生效，
    编辑器预览与真实运行的结果对不上。
    """
    monkeypatch.setattr(outbound, "request_with_checked_redirects", _FakeOutbound([httpx.ConnectError("boom")] * 2))
    graph = {
        "nodes": [START, _http("h", error_handling={"max_retries": 1, "retry_interval_ms": 0,
                                                   "on_error": "default", "default_output": {"fallback": True}}),
                  _code("after", "result = input")],
        "edges": [_edge("s", "h"), _edge("h", "after")],
    }
    result = _invoke(graph)  # run_id=None：与 test_run_workflow 同一路径
    assert result["output"] == {"fallback": True}


# ---------------------------------------------------------------- 4. 不可重试

def test_code_node_execution_error_is_not_retried(client, auth_headers):
    graph = {
        "nodes": [START, _code("c", "raise ValueError('boom')", error_handling={"max_retries": 3, "retry_interval_ms": 0}),
                  _node("e", "end")],
        "edges": [_edge("s", "c"), _edge("c", "e")],
    }
    with _published(client, auth_headers, graph) as wid:
        body = _run_workflow(client, auth_headers, wid)
        assert body["status"] == "failed" and "boom" in body["error"]
        rows = _log_rows(body["run_id"])
    assert [(r["attempt"], r["status"]) for r in rows if r["node_id"] == "c"] == [(1, "failed")]


@pytest.mark.parametrize("exc,retryable", [
    (TimeoutError("t"), True),
    (ConnectionError("c"), True),
    (httpx.ConnectError("c"), True),
    (httpx.ReadTimeout("t"), True),
    (httpx.HTTPStatusError("5xx", request=httpx.Request("GET", "http://x"), response=httpx.Response(503)), True),
    (httpx.HTTPStatusError("4xx", request=httpx.Request("GET", "http://x"), response=httpx.Response(404)), False),
    (BizError(400, "参数错误"), False),
    (BizError(500, "代码执行失败"), False),
    (ValueError("工具不存在"), False),
    (cancel.RunCancelled("已取消"), False),
    (GraphInterrupt(()), False),
])
def test_is_retryable_only_covers_transport_failures(exc, retryable):
    assert error_policy.is_retryable(exc) is retryable


def test_openai_transport_errors_are_retryable():
    import openai

    request = httpx.Request("POST", "https://api.example.com/v1")
    assert error_policy.is_retryable(openai.APITimeoutError(request=request))
    assert error_policy.is_retryable(openai.APIConnectionError(request=request))
    assert error_policy.is_retryable(openai.InternalServerError("500", response=httpx.Response(500, request=request), body=None))


# ---------------------------------------------------------------- 5. 取消与中断

def test_wrapper_never_swallows_cancel_or_review_interrupt():
    """取消与审核中断不是故障：即使配了 on_error=default 也必须原样抛出，不能走默认输出把流程继续下去。"""
    marks: list[tuple] = []
    policy = error_policy.ErrorPolicy(max_retries=3, on_error="default", default_output="fallback")

    def cancelled(_state):
        raise cancel.RunCancelled("运行已取消")

    def interrupted(_state):
        raise GraphInterrupt(())

    for fn, expected in ((cancelled, cancel.RunCancelled), (interrupted, GraphInterrupt)):
        wrapped = error_policy.wrap_with_error_handling(
            fn, policy=policy, node_type="code", node_id="n", run_id=None,
            mark_exception=lambda *args: marks.append(args))
        with pytest.raises(expected):
            wrapped({})
    assert marks == []


def test_cancel_during_retry_wait_stops_immediately_without_new_logs(monkeypatch):
    fake = _FakeOutbound([httpx.ConnectError("boom")] * 10)
    monkeypatch.setattr(outbound, "request_with_checked_redirects", fake)
    graph = {
        "nodes": [START, _http("h", error_handling={"max_retries": 3, "retry_interval_ms": 5000}), _node("e", "end")],
        "edges": [_edge("s", "h"), _edge("h", "e")],
    }
    db = SessionLocal()
    run = _make_run(db)
    run_id = run.id
    errors: list[BaseException] = []

    def target():
        try:
            _invoke(graph, run_id=run_id)
        except BaseException as e:  # noqa: BLE001 取消信号要原样拿到，断言它是 RunCancelled
            errors.append(e)

    thread = threading.Thread(target=target)
    thread.start()
    try:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if [r for r in _log_rows(run_id) if r["node_id"] == "h" and r["status"] == "failed"]:
                break
            time.sleep(0.02)
        else:
            pytest.fail("等待第一次尝试的失败日志超时")
        cancel.mark(run_id)
        thread.join(timeout=3)
        assert not thread.is_alive(), "取消后重试等待没有立刻结束（仍在等 retry_interval）"
        rows = _log_rows(run_id)
        assert [r["attempt"] for r in rows if r["node_id"] == "h"] == [1], "取消后不该再新增尝试日志"
        assert errors and isinstance(errors[0], cancel.RunCancelled)
        assert fake.calls == 1
    finally:
        cancel.discard(run_id)
        _drop_run(db, run)
        db.close()


# ---------------------------------------------------------------- 6. HTTP 超时

def test_http_timeout_comes_from_error_handling(monkeypatch):
    fake = _FakeOutbound()
    monkeypatch.setattr(outbound, "request_with_checked_redirects", fake)
    graph = {
        "nodes": [START, _http("h", error_handling={"timeout_s": 7}), _node("e", "end")],
        "edges": [_edge("s", "h"), _edge("h", "e")],
    }
    assert _invoke(graph)["output"] == "ok"
    assert fake.timeouts == [7]


def test_http_timeout_defaults_to_30_seconds_without_config(monkeypatch):
    fake = _FakeOutbound()
    monkeypatch.setattr(outbound, "request_with_checked_redirects", fake)
    graph = {"nodes": [START, _http("h"), _node("e", "end")], "edges": [_edge("s", "h"), _edge("h", "e")]}
    assert _invoke(graph)["output"] == "ok"
    assert fake.timeouts == [30]


# ---------------------------------------------------------------- 7. 校验

def _simple_http_graph(**error_handling) -> dict:
    return {
        "nodes": [START, _http("h", error_handling=error_handling), _node("e", "end")],
        "edges": [_edge("s", "h"), _edge("h", "e")],
    }


@pytest.mark.parametrize("error_handling,expected", [
    ({"max_retries": 9}, "重试次数"),
    ({"max_retries": -1}, "重试次数"),
    ({"max_retries": "2"}, "必须是整数"),
    ({"retry_interval_ms": 6000}, "重试间隔"),
    ({"timeout_s": 0}, "超时秒数"),
    ({"timeout_s": 601}, "超时秒数"),
    ({"on_error": "ignore"}, "on_error"),
    ({"on_error": "default"}, "default_output"),
])
def test_error_handling_config_is_validated(error_handling, expected):
    errors = validate_graph(_simple_http_graph(**error_handling))
    assert errors and any("节点 h" in e and expected in e for e in errors), errors


def test_valid_error_handling_passes_validation():
    assert validate_graph(_simple_http_graph(max_retries=5, retry_interval_ms=5000, timeout_s=600,
                                             on_error="default", default_output=None)) == []


def test_error_edge_on_node_without_branch_config_is_rejected():
    graph = {
        "nodes": [START, _code("c", "result = 1"), _code("alt", "result = 2"), _node("e", "end")],
        "edges": [_edge("s", "c"), _edge("c", "e"), _edge("c", "alt", "error"), _edge("alt", "e")],
    }
    errors = validate_graph(graph)
    assert any("节点 c" in e and "失败分支" in e for e in errors), errors


def test_branch_node_requires_exactly_one_error_edge_and_at_most_one_normal_edge():
    graph = {
        "nodes": [START, _http("h", error_handling={"on_error": "branch"}), _code("a", "result = 1"),
                  _code("b", "result = 2"), _code("c", "result = 3"), _node("e", "end")],
        "edges": [_edge("s", "h"), _edge("h", "a"), _edge("h", "b"), _edge("h", "c", "error"),
                  _edge("h", "e", "error"), _edge("a", "e"), _edge("b", "e"), _edge("c", "e")],
    }
    errors = validate_graph(graph)
    assert any("节点 h" in e and "2 条失败分支" in e for e in errors), errors
    assert any("节点 h" in e and "普通出边最多一条" in e for e in errors), errors

    # 缺失败分支同样是结构错误
    missing = {
        "nodes": [START, _http("h", error_handling={"on_error": "branch"}), _code("a", "result = 1"), _node("e", "end")],
        "edges": [_edge("s", "h"), _edge("h", "a"), _edge("a", "e")],
    }
    assert any("缺少失败分支" in e for e in validate_graph(missing))


def test_branch_node_without_any_outgoing_edge_is_rejected():
    """选了"走失败分支"却一条线都没连：保存就要拦。

    放行的话，节点失败时 error 一路映射到 END，整条运行按"成功"收尾 —— 失败被静默吞掉。
    """
    graph = {
        "nodes": [START, _http("h", error_handling={"on_error": "branch"}), _node("e", "end")],
        "edges": [_edge("s", "h")],
    }
    errors = validate_graph(graph)
    assert any("节点 h" in e and "缺少失败分支" in e for e in errors), errors


def test_branch_inside_parallel_branch_is_rejected():
    graph = {
        "nodes": [START, _node("par", "parallel"),
                  _http("a", error_handling={"on_error": "branch"}), _code("b", "result = 'b'"),
                  _node("join", "join"), _node("e", "end")],
        "edges": [_edge("s", "par"), _edge("par", "a"), _edge("a", "join"), _edge("par", "b"),
                  _edge("b", "join"), _edge("join", "e")],
    }
    errors = validate_graph(graph)
    assert any("节点 a" in e and "并行分支内" in e and "默认输出" in e for e in errors), errors


# ---------------------------------------------------------------- 8. 存量图行为不变

def test_graph_without_error_handling_behaves_as_before():
    graph = {
        "nodes": [START, _code("c1", "result = 'a:' + str(input)"), _code("c2", "result = 'b:' + str(input)"),
                  _node("e", "end")],
        "edges": [_edge("s", "c1"), _edge("c1", "c2"), _edge("c2", "e")],
    }
    assert validate_graph(graph) == []
    result = _invoke(graph, input_value="x")
    assert result["steps"] == [code_step(), code_step()]
    assert result["node_outputs"] == {"c1": "a:x", "c2": "b:a:x"} and result["output"] == "b:a:x"
    assert not result.get("node_routes"), "没配失败分支的图不该写路由值"
