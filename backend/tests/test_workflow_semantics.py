"""工作流引擎的五处"不报错、但结果不对"（2026-12-06 盘点，docs/15 WF-11 / WF-16 / WF-10 / WF-09）。

1. 人工审核点"驳回"后下游照样执行，前端却提示"已拒绝"；
2. 所有循环节点共用一个 loop_index：第二个循环一次都不执行；"循环 3 次"循环体只跑 2 次；
3. 工具不存在 / 重名时节点标 failed，却把错误文本当正常输出继续往下跑；
4. 节点日志的输入输出写死截到 500 字，排查时看不到完整的上游输出；
5. 条件 / 循环的分支值不校验：拼错或少画的分支运行时 KeyError，两条出边都不填分支值时一条被静默覆盖。
"""
from __future__ import annotations

import uuid

import pytest
from langgraph.types import Command

from app.db.models import Run, RunNode
from app.db.session import SessionLocal
from app.services import run_service
from app.workflow import engine
from app.workflow.engine import ReviewRejected, build_workflow
from app.workflow.validation import validate_graph
from tests.sandbox_steps import code_step

START = {"id": "s", "type": "start", "config": {"variables": [{"name": "input", "type": "text", "description": ""}]}}


def _node(node_id: str, node_type: str, **config) -> dict:
    return {"id": node_id, "type": node_type, "config": config}


def _edge(src: str, dst: str, when: str | None = None) -> dict:
    return {"from": src, "to": dst, **({"when": when} if when else {})}


def _code(node_id: str, code: str) -> dict:
    return _node(node_id, "code", code=code)


def _cfg() -> dict:
    return {"configurable": {"thread_id": "semantics-" + uuid.uuid4().hex[:12]}}


# ---------- 循环：每个循环节点各自计数，次数 = 循环体执行次数 ----------

def test_loop_first_topology_runs_body_exactly_count_times():
    """loop 在前（s → loop →(loop) body → loop →(exit) e）：count=3 时循环体执行 3 次。此前只执行 2 次。"""
    graph = {
        "nodes": [START, _node("loop", "loop", count=3), _code("body", "result = 'ran'"), _node("e", "end")],
        "edges": [_edge("s", "loop"), _edge("loop", "body", "loop"), _edge("loop", "e", "exit"), _edge("body", "loop")],
    }
    result = build_workflow(graph).invoke({"input": "x", "steps": []}, _cfg())
    assert result["steps"].count(code_step()) == 3


def test_body_first_topology_runs_body_exactly_count_times():
    """循环体在前（s → body → loop →(loop) body，(exit) e）：count=3 时同样执行 3 次。"""
    graph = {
        "nodes": [START, _code("body", "result = 'ran'"), _node("loop", "loop", count=3), _node("e", "end")],
        "edges": [_edge("s", "body"), _edge("body", "loop"), _edge("loop", "body", "loop"), _edge("loop", "e", "exit")],
    }
    result = build_workflow(graph).invoke({"input": "x", "steps": []}, _cfg())
    assert result["steps"].count(code_step()) == 3


def test_two_sequential_loops_each_run_their_own_count():
    """两个先后串联的循环各数各的：此前第二个循环沿用第一个的计数，循环体一次都不执行。"""
    graph = {
        "nodes": [
            START, _node("l1", "loop", count=2), _code("b1", "result = 'one'"),
            _node("l2", "loop", count=2), _code("b2", "result = 'two'"), _node("e", "end"),
        ],
        "edges": [
            _edge("s", "l1"), _edge("l1", "b1", "loop"), _edge("b1", "l1"), _edge("l1", "l2", "exit"),
            _edge("l2", "b2", "loop"), _edge("b2", "l2"), _edge("l2", "e", "exit"),
        ],
    }
    result = build_workflow(graph).invoke({"input": "x", "steps": []}, _cfg())
    assert result["steps"].count(code_step()) == 4
    assert result["node_outputs"]["b2"] == "two"


def test_expression_loop_that_never_exits_fails_with_limit(monkeypatch):
    """表达式永远为真的循环：超过 LOOP_MAX_ITERATIONS 次明确失败，而不是一直跑到框架的递归上限。"""
    monkeypatch.setattr(engine.settings, "LOOP_MAX_ITERATIONS", 3)
    graph = {
        "nodes": [START, _node("loop", "loop", expression="1 == 1"), _code("body", "result = 'ran'"), _node("e", "end")],
        "edges": [_edge("s", "loop"), _edge("loop", "body", "loop"), _edge("loop", "e", "exit"), _edge("body", "loop")],
    }
    with pytest.raises(Exception, match="超过上限"):
        build_workflow(graph).invoke({"input": "x", "steps": []}, _cfg())


# ---------- 人工审核：驳回不再继续往下跑 ----------

def _review_graph(with_reject_branch: bool = False) -> dict:
    nodes = [START, _node("review", "human_review", instruction="请审核"), _code("post", "result = 'post'"), _node("e", "end")]
    edges = [_edge("s", "review"), _edge("review", "post"), _edge("post", "e")]
    if with_reject_branch:
        nodes.append(_code("notify", "result = 'rejected-path'"))
        edges = [_edge("s", "review"), _edge("review", "post", "approved"), _edge("review", "notify", "rejected"),
                 _edge("post", "e"), _edge("notify", "e")]
    return {"nodes": nodes, "edges": edges}


def test_review_rejected_without_branch_stops_the_flow():
    g = build_workflow(_review_graph())
    cfg = _cfg()
    g.invoke({"input": "x", "steps": []}, cfg)
    with pytest.raises(ReviewRejected, match="审核驳回"):
        g.invoke(Command(resume={"decision": "rejected", "comment": "数据不对"}), cfg)


def test_review_approved_without_branch_continues():
    g = build_workflow(_review_graph())
    cfg = _cfg()
    g.invoke({"input": "x", "steps": []}, cfg)
    result = g.invoke(Command(resume={"decision": "approved"}), cfg)
    assert result["node_outputs"]["post"] == "post"


@pytest.mark.parametrize("verdict,expected_node,absent_node", [("approved", "post", "notify"), ("rejected", "notify", "post")])
def test_review_branches_route_by_decision(verdict, expected_node, absent_node):
    graph = _review_graph(with_reject_branch=True)
    assert validate_graph(graph) == []
    g = build_workflow(graph)
    cfg = _cfg()
    g.invoke({"input": "x", "steps": []}, cfg)
    result = g.invoke(Command(resume={"decision": verdict}), cfg)
    assert expected_node in result["node_outputs"]
    assert absent_node not in result["node_outputs"]


def test_review_edge_with_unknown_branch_value_is_rejected_by_validation():
    graph = _review_graph()
    graph["edges"][1]["when"] = "maybe"
    assert any("审核节点" in e for e in validate_graph(graph))


def test_review_with_two_rejected_branches_is_rejected_by_validation():
    graph = _review_graph(with_reject_branch=True)
    graph["edges"].append(_edge("review", "post", "rejected"))
    assert any("审核节点" in e for e in validate_graph(graph))


# ---------- 条件 / 循环的分支值：拼错与重复在保存时拦下，少画的分支按流程结束 ----------

def _cond_graph(*branches: tuple[str, str | None]) -> dict:
    """s → c（input == 'go'）→ 各分支的代码节点 → e；branches 是 (目标节点, when)。"""
    targets = sorted({t for t, _ in branches})
    return {
        "nodes": [START, _node("c", "condition", expression="input == 'go'"),
                  *[_code(t, f"result = '{t}'") for t in targets], _node("e", "end")],
        "edges": [_edge("s", "c"), *[_edge("c", t, w) for t, w in branches], *[_edge(t, "e") for t in targets]],
    }


def test_condition_without_false_branch_ends_the_flow_when_false():
    """只画 true 分支、条件不成立：流程到此正常结束。此前 LangGraph 抛 KeyError: 'false'，整条运行失败。"""
    graph = _cond_graph(("a", "true"))
    assert validate_graph(graph) == []
    result = build_workflow(graph).invoke({"input": "stop", "steps": []}, _cfg())
    assert "a" not in (result.get("node_outputs") or {})
    assert result["steps"] == ["condition:False"]


def test_condition_with_two_edges_on_the_same_branch_is_rejected():
    """两条出边都没填分支值（都按 true 算）：此前后一条静默覆盖前一条，a 分支永远不会执行。"""
    errors = validate_graph(_cond_graph(("a", None), ("b", None)))
    assert any("条件节点 c" in e and "2 条 true 分支" in e for e in errors), errors


def test_condition_branch_value_must_be_true_or_false():
    """分支值写成 True（大写）：此前保存通过，条件成立时 KeyError: 'true'。"""
    errors = validate_graph(_cond_graph(("a", "True"), ("b", "false")))
    assert any("条件节点 c" in e and "'True'" in e for e in errors), errors


def _loop_graph(*loop_edges: tuple[str, str | None]) -> dict:
    nodes = [START, _node("loop", "loop", count=2), _code("body", "result = 'ran'"), _node("e", "end")]
    edges = [_edge("s", "loop"), *[_edge("loop", t, w) for t, w in loop_edges], _edge("body", "loop")]
    return {"nodes": nodes, "edges": edges}


def test_loop_without_exit_branch_ends_the_flow_after_last_iteration():
    """没画 exit 分支：跑满次数后流程结束，而不是 KeyError: 'exit'。"""
    graph = _loop_graph(("body", "loop"))
    assert validate_graph(graph) == []
    result = build_workflow(graph).invoke({"input": "x", "steps": []}, _cfg())
    assert result["steps"].count(code_step()) == 2


@pytest.mark.parametrize("loop_edges,expected", [
    ((("body", "continue"), ("e", "exit")), "'continue'"),
    ((("body", "loop"), ("e", "loop")), "2 条 loop 分支"),
    ((("e", "exit"),), "缺少 loop 分支"),
])
def test_loop_branch_values_are_validated(loop_edges, expected):
    errors = validate_graph(_loop_graph(*loop_edges))
    assert any("循环节点 loop" in e and expected in e for e in errors), errors


# ---------- 工具不存在：节点失败，整条运行失败 ----------

def test_missing_tool_fails_the_run_instead_of_passing_error_downstream():
    graph = {
        "nodes": [START, _node("t", "tool", tool_name="pytest-no-such-tool-" + uuid.uuid4().hex[:8]),
                  _code("after", "result = 'should-not-run'"), _node("e", "end")],
        "edges": [_edge("s", "t"), _edge("t", "after"), _edge("after", "e")],
    }
    with pytest.raises(Exception, match="工具不存在"):
        build_workflow(graph).invoke({"input": "{}", "steps": []}, _cfg())


# ---------- 节点日志：按配置的上限保留，超出时标注原长度 ----------

def test_node_log_keeps_output_up_to_limit_and_marks_truncation(monkeypatch):
    monkeypatch.setattr(engine.settings, "WORKFLOW_NODE_LOG_MAX_CHARS", 1000)
    short = engine._log_payload("x" * 600)
    assert short == {"data": '"' + "x" * 600 + '"'}  # 600 字超过旧上限 500，现在完整保留
    long = engine._log_payload("y" * 5000)
    assert long["truncated"] is True and long["original_length"] == 5002 and len(long["data"]) == 1000


def test_run_detail_exposes_node_log_original_length():
    """运行详情的节点日志带出原文长度：截断过的给原长度，没截断的为 null —— 页面据此提示"已截断"，
    此前详情只回 data，截没截过页面无从得知，标题还写着过时的"截断 500 字符"。"""
    node = RunNode(node_id="n", node_type="code", status="success",
                   input={"data": "abc"}, output={"data": "y" * 10, "truncated": True, "original_length": 5002})
    item = run_service._node_dict(node)
    assert item["input"] == "abc" and item["input_original_length"] is None
    assert item["output"] == "y" * 10 and item["output_original_length"] == 5002


# ---------- 接口层：驳回把运行收尾为 cancelled，续跑请求体要说清楚是通过还是驳回 ----------

def _published_review_workflow(client, auth_headers) -> int:
    r = client.post("/api/v1/workflows", headers=auth_headers, json={
        "name": "pytest-review-" + uuid.uuid4().hex[:6], "description": "审核驳回语义", "graph": _review_graph(),
    })
    assert r.status_code == 200, r.text
    wid = r.json()["id"]
    p = client.post(f"/api/v1/workflows/{wid}/publish", headers=auth_headers, json={})
    assert p.status_code == 200, p.text
    return wid


def test_api_reject_finalizes_run_as_cancelled_and_skips_downstream(client, auth_headers):
    wid = _published_review_workflow(client, auth_headers)
    try:
        run = client.post(f"/api/v1/workflows/{wid}/run", headers=auth_headers, json={"inputs": {"input": "x"}})
        assert run.status_code == 200, run.text
        assert run.json()["status"] == "awaiting_review"
        run_id = run.json()["run_id"]
        r = client.post(f"/api/v1/workflows/{wid}/runs/{run_id}/resume", headers=auth_headers,
                        json={"decision": {"decision": "rejected", "comment": "数据不对"}})
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "cancelled"
        db = SessionLocal()
        try:
            row = db.get(Run, run_id)
            assert row is not None and row.status == "cancelled"
            assert "审核驳回" in (row.error or "") and "数据不对" in (row.error or "")
            assert db.query(RunNode).filter(RunNode.run_id == run_id, RunNode.node_id == "post").count() == 0
        finally:
            db.close()
    finally:
        client.delete(f"/api/v1/workflows/{wid}", headers=auth_headers)


@pytest.mark.parametrize("body", [{"decision": {}}, {"decision": {"approved": True}}, {"decision": {"decision": "maybe"}},
                                  {"decision": {"decision": "approved", "comment": "x" * 1001}}])
def test_api_resume_requires_explicit_verdict(client, auth_headers, body):
    wid = _published_review_workflow(client, auth_headers)
    try:
        run = client.post(f"/api/v1/workflows/{wid}/run", headers=auth_headers, json={"inputs": {"input": "x"}})
        run_id = run.json()["run_id"]
        r = client.post(f"/api/v1/workflows/{wid}/runs/{run_id}/resume", headers=auth_headers, json=body)
        assert r.status_code == 422, r.text
    finally:
        client.delete(f"/api/v1/workflows/{wid}", headers=auth_headers)
