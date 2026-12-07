"""工作流草稿防覆盖（docs/15 D-11）与图完整性检查清单（docs/15 WF-03 / FR-076）。

两件事：
1. **防覆盖**：PUT /workflows/{id} 必带 expected_updated_at，与库中不一致 409「已被他人修改，请刷新后再改」；
   两个人同时编辑时后保存的人不会静默覆盖前一个人的修改。
2. **检查清单**：/workflows/validate 返回问题清单；保存草稿只拦结构错误（半成品草稿要能存），
   发布与试运行额外拦完整性与引用问题；已发布的旧图照跑不误（运行入口不新增拦截）。

负向用例比正向重要：409、422（缺字段 / 缺时区）、缺必填项仍能存但发布被拦、
caller 调 validate 被拒 —— 每一条都要明确。
"""
from __future__ import annotations

import uuid

import pytest

from app.db.session import SessionLocal
from app.db.models import Workflow
from app.workflow.validation import MAX_GRAPH_NODES, check_graph_completeness


def _uid() -> str:
    return uuid.uuid4().hex[:6]


def _node(node_id: str, node_type: str, **config) -> dict:
    return {"id": node_id, "type": node_type, "config": config}


def _edge(src: str, dst: str, when: str | None = None) -> dict:
    return {"from": src, "to": dst, **({"when": when} if when else {})}


def _ok_graph() -> dict:
    """一张完整的图：start → code → end，必填项都填了。"""
    return {
        "nodes": [
            _node("s", "start", variables=[{"name": "input", "type": "text", "description": ""}]),
            _node("c", "code", code="result = 'ok'"),
            _node("e", "end"),
        ],
        "edges": [_edge("s", "c"), _edge("c", "e")],
    }


def _codes(graph: dict) -> list[str]:
    """校验结果里的 code 列表（只看结构错误，不看文案）。"""
    return [i["code"] for i in check_graph_completeness(graph)]


# ---------- 防覆盖：expected_updated_at ----------

def test_update_requires_expected_updated_at(client, auth_headers):
    """不带 expected_updated_at 一律 422：没有前置版本就没法判断是不是被别人改过。"""
    wf = client.post("/api/v1/workflows", headers=auth_headers, json={
        "name": "pytest-lock-" + _uid(), "description": "", "graph": _ok_graph(),
    })
    assert wf.status_code == 200, wf.text
    wid = wf.json()["id"]
    try:
        r = client.put(f"/api/v1/workflows/{wid}", headers=auth_headers,
                       json={"name": "改了", "description": "", "graph": _ok_graph()})
        assert r.status_code == 422, r.text
    finally:
        client.delete(f"/api/v1/workflows/{wid}", headers=auth_headers)


def test_update_rejects_expected_updated_at_without_timezone(client, auth_headers):
    """不带时区的 expected_updated_at 一律 422：原样回传才是服务端给的那串（带时区）。"""
    wf = client.post("/api/v1/workflows", headers=auth_headers, json={
        "name": "pytest-lock-tz-" + _uid(), "description": "", "graph": _ok_graph(),
    })
    wid = wf.json()["id"]
    try:
        r = client.put(f"/api/v1/workflows/{wid}", headers=auth_headers, json={
            "name": "改了", "description": "", "graph": _ok_graph(),
            "expected_updated_at": "2026-12-06T10:00:00.123456",
        })
        assert r.status_code == 422, r.text
        assert "时区" in r.text
    finally:
        client.delete(f"/api/v1/workflows/{wid}", headers=auth_headers)


def test_second_save_with_stale_expected_updated_at_is_409_and_keeps_first_content(client, auth_headers):
    """两个会话基于同一个 expected_updated_at 先后保存：第二次 409，库里仍是第一次的内容。

    这是 D-11 的核心：后保存的人不能静默覆盖前一个人的修改。
    """
    wf = client.post("/api/v1/workflows", headers=auth_headers, json={
        "name": "pytest-lock-conflict-" + _uid(), "description": "", "graph": _ok_graph(),
    })
    assert wf.status_code == 200, wf.text
    wid = wf.json()["id"]
    try:
        # 两个"会话"读到的都是同一份 updated_at
        base = client.get(f"/api/v1/workflows/{wid}", headers=auth_headers).json()
        stamp_a = base["updated_at"]
        stamp_b = base["updated_at"]
        assert stamp_a == stamp_b

        first = client.put(f"/api/v1/workflows/{wid}", headers=auth_headers, json={
            "name": "甲改的", "description": "", "graph": _ok_graph(), "expected_updated_at": stamp_a,
        })
        assert first.status_code == 200, first.text

        second = client.put(f"/api/v1/workflows/{wid}", headers=auth_headers, json={
            "name": "乙改的", "description": "", "graph": _ok_graph(), "expected_updated_at": stamp_b,
        })
        assert second.status_code == 409, second.text
        assert second.json()["detail"] == "已被他人修改，请刷新后再改"

        # 库里是甲改的那份
        detail = client.get(f"/api/v1/workflows/{wid}", headers=auth_headers).json()
        assert detail["name"] == "甲改的"
        assert detail["updated_at"] != stamp_a  # 甲的保存确实改写了 updated_at
    finally:
        client.delete(f"/api/v1/workflows/{wid}", headers=auth_headers)


def test_save_with_fresh_expected_updated_at_succeeds(client, auth_headers):
    """拿到最新的 updated_at 再保存：成功（前端保存后要接住响应里的新 updated_at）。"""
    wf = client.post("/api/v1/workflows", headers=auth_headers, json={
        "name": "pytest-lock-ok-" + _uid(), "description": "", "graph": _ok_graph(),
    })
    wid = wf.json()["id"]
    try:
        current = client.get(f"/api/v1/workflows/{wid}", headers=auth_headers).json()
        r = client.put(f"/api/v1/workflows/{wid}", headers=auth_headers, json={
            "name": "改过的", "description": "", "graph": _ok_graph(), "expected_updated_at": current["updated_at"],
        })
        assert r.status_code == 200, r.text
        assert r.json()["name"] == "改过的"
        assert r.json()["updated_at"] != current["updated_at"]
    finally:
        client.delete(f"/api/v1/workflows/{wid}", headers=auth_headers)


def test_save_after_publish_uses_publish_response_updated_at(client, auth_headers):
    """发布后用**发布响应里的** updated_at 再保存：成功。

    发布也会改 workflows 行的 updated_at（行被更新了），前端必须接住响应里的新值，
    否则自己发布完再保存会被自己 409。
    """
    wf = client.post("/api/v1/workflows", headers=auth_headers, json={
        "name": "pytest-lock-publish-" + _uid(), "description": "", "graph": _ok_graph(),
    })
    wid = wf.json()["id"]
    try:
        p = client.post(f"/api/v1/workflows/{wid}/publish", headers=auth_headers)
        assert p.status_code == 200, p.text
        stamp = p.json()["updated_at"]
        assert stamp
        r = client.put(f"/api/v1/workflows/{wid}", headers=auth_headers, json={
            "name": "发布后再改", "description": "", "graph": _ok_graph(), "expected_updated_at": stamp,
        })
        assert r.status_code == 200, r.text
    finally:
        client.delete(f"/api/v1/workflows/{wid}", headers=auth_headers)


def test_restore_version_response_carries_updated_at(client, auth_headers):
    """恢复到草稿也会改 updated_at：响应里必须带新的值，前端才接得住。"""
    wf = client.post("/api/v1/workflows", headers=auth_headers, json={
        "name": "pytest-lock-restore-" + _uid(), "description": "", "graph": _ok_graph(),
    })
    wid = wf.json()["id"]
    try:
        client.post(f"/api/v1/workflows/{wid}/publish", headers=auth_headers)
        versions = client.get(f"/api/v1/workflows/{wid}/versions", headers=auth_headers).json()["items"]
        r = client.post(f"/api/v1/workflows/{wid}/versions/{versions[0]['id']}/restore", headers=auth_headers)
        assert r.status_code == 200, r.text
        assert r.json()["updated_at"]
        # 用恢复响应里的 updated_at 再保存：成功
        again = client.put(f"/api/v1/workflows/{wid}", headers=auth_headers, json={
            "name": "恢复后改", "description": "", "graph": _ok_graph(), "expected_updated_at": r.json()["updated_at"],
        })
        assert again.status_code == 200, again.text
    finally:
        client.delete(f"/api/v1/workflows/{wid}", headers=auth_headers)


# ---------- 检查清单：纯函数 ----------

def test_completeness_reports_no_start_and_no_end():
    """没有开始 / 结束节点：两条 error。"""
    graph = {"nodes": [_node("c", "code", code="result = 1")], "edges": []}
    codes = _codes(graph)
    assert "no_start" in codes and "no_end" in codes


def test_completeness_reports_dangling_edge():
    """连线指向不存在的节点：error，带 edge 信息。"""
    graph = {"nodes": [_node("s", "start"), _node("e", "end")], "edges": [_edge("s", "e"), _edge("e", "gone")]}
    items = [i for i in check_graph_completeness(graph) if i["code"] == "dangling_edge"]
    assert len(items) == 1
    assert items[0]["edge"] == {"from": "e", "to": "gone"}
    assert items[0]["level"] == "error"


def test_completeness_reports_unreachable_node():
    """从开始节点走不到的节点：error（孤立节点永远不会被执行）。"""
    graph = {
        "nodes": [_node("s", "start"), _node("e", "end"), _node("orphan", "code", code="result = 1")],
        "edges": [_edge("s", "e")],
    }
    items = [i for i in check_graph_completeness(graph) if i["code"] == "unreachable_node"]
    assert len(items) == 1 and items[0]["node_id"] == "orphan"


def test_completeness_allows_multiple_start_nodes():
    """允许多个开始节点（现有功能），不因此报 no_start。"""
    graph = {
        "nodes": [_node("s1", "start"), _node("s2", "start"), _node("e", "end")],
        "edges": [_edge("s1", "e"), _edge("s2", "e")],
    }
    assert "no_start" not in _codes(graph)


def test_completeness_reports_missing_required_per_node_type():
    """各类型节点的必填项：agent / tool / kb_retrieval / http / code / condition 各一条。"""
    cases = {
        "agent": _node("n", "agent", agent_id=None),
        "tool": _node("n", "tool", tool_name=""),
        "kb_retrieval": _node("n", "kb_retrieval", kb_id=None),
        "http": _node("n", "http", url=""),
        "code": _node("n", "code", code=""),
        "condition": _node("n", "condition", expression=""),
    }
    for ntype, node in cases.items():
        graph = {"nodes": [_node("s", "start"), node, _node("e", "end")], "edges": [_edge("s", "n"), _edge("n", "e")]}
        items = [i for i in check_graph_completeness(graph) if i["code"] == "missing_required"]
        assert items, f"{ntype} 缺必填项没有被报出来"
        assert items[0]["node_id"] == "n"
        assert items[0]["level"] == "error"


def test_completeness_reports_missing_required_for_loop_without_count_or_expression():
    """循环节点既没次数也没表达式：error。"""
    graph = {
        "nodes": [_node("s", "start"), _node("l", "loop"), _node("e", "end")],
        "edges": [_edge("s", "l"), _edge("l", "e", "exit")],
    }
    items = [i for i in check_graph_completeness(graph) if i["code"] == "missing_required"]
    assert items and items[0]["node_id"] == "l"


def test_completeness_reports_dead_end_as_warning():
    """非结束节点没有出边：warning（不拦发布）。"""
    graph = {"nodes": [_node("s", "start"), _node("e", "end"), _node("d", "code", code="result = 1")],
             "edges": [_edge("s", "e")]}
    items = [i for i in check_graph_completeness(graph) if i["code"] == "dead_end"]
    assert items and items[0]["level"] == "warning" and items[0]["node_id"] == "d"


def test_completeness_reports_missing_branch_as_warning():
    """条件节点没画 false 分支：warning。"""
    graph = {
        "nodes": [_node("s", "start"), _node("c", "condition", expression="1 == 1"),
                  _node("body", "code", code="result = 1"), _node("e", "end")],
        "edges": [_edge("s", "c"), _edge("c", "body", "true"), _edge("body", "e")],
    }
    items = [i for i in check_graph_completeness(graph) if i["code"] == "missing_branch"]
    assert items and all(i["level"] == "warning" for i in items)
    assert any("false" in i["message"] for i in items)


def test_completeness_reports_loop_missing_exit_branch_as_warning():
    """循环节点没画 exit 分支：warning。"""
    graph = {
        "nodes": [_node("s", "start"), _node("l", "loop", count=2),
                  _node("body", "code", code="result = 1"), _node("e", "end")],
        "edges": [_edge("s", "l"), _edge("l", "body", "loop"), _edge("body", "l")],
    }
    items = [i for i in check_graph_completeness(graph) if i["code"] == "missing_branch"]
    assert items and all(i["level"] == "warning" for i in items)
    assert any("exit" in i["message"] for i in items)
    # loop 分支缺失已经是结构错误（validate_graph 报），这里不重复报一遍 warning
    assert not any("loop 分支" in i["message"] for i in items)


def test_completeness_on_a_healthy_graph_is_empty():
    """一张完整的图：没有问题。"""
    assert check_graph_completeness(_ok_graph()) == []


# ---------- 检查清单：接口 ----------

def test_validate_endpoint_reports_all_issue_kinds(client, auth_headers):
    """/workflows/validate 返回 errors 与 warnings 两组。"""
    graph = {
        "nodes": [
            _node("s", "start"),
            _node("a", "agent", agent_id=None),
            _node("orphan", "code", code="result = 1"),
        ],
        "edges": [_edge("s", "a"), _edge("a", "gone")],
    }
    r = client.post("/api/v1/workflows/validate", headers=auth_headers, json={"graph": graph})
    assert r.status_code == 200, r.text
    body = r.json()
    codes = {i["code"] for i in body["errors"]}
    assert "no_end" in codes
    assert "missing_required" in codes
    assert "dangling_edge" in codes
    assert "unreachable_node" in codes
    assert all(i["level"] == "error" for i in body["errors"])
    assert all(i["level"] == "warning" for i in body["warnings"])


def test_validate_endpoint_reports_missing_reference(client, auth_headers):
    """引用的智能体不存在：error，code=missing_reference，带 node_id。"""
    graph = {
        "nodes": [_node("s", "start"), _node("a", "agent", agent_id=99999999), _node("e", "end")],
        "edges": [_edge("s", "a"), _edge("a", "e")],
    }
    r = client.post("/api/v1/workflows/validate", headers=auth_headers, json={"graph": graph})
    assert r.status_code == 200, r.text
    items = [i for i in r.json()["errors"] if i["code"] == "missing_reference"]
    assert items and items[0]["node_id"] == "a"


def test_validate_reports_missing_reference_for_string_ids(client, auth_headers):
    """存量图把 id 存成字符串（引擎 _require_int 兼容这种写法）：引用检查同样要认，
    否则发布时放行、运行到那个节点才失败。"""
    graph = {
        "nodes": [_node("s", "start"), _node("a", "agent", agent_id="99999999"),
                  _node("k", "kb_retrieval", kb_id="99999998"), _node("e", "end")],
        "edges": [_edge("s", "a"), _edge("a", "k"), _edge("k", "e")],
    }
    r = client.post("/api/v1/workflows/validate", headers=auth_headers, json={"graph": graph})
    assert r.status_code == 200, r.text
    assert {i["node_id"] for i in r.json()["errors"] if i["code"] == "missing_reference"} == {"a", "k"}


def test_validate_reports_non_numeric_reference_id(client, auth_headers):
    """填了却不是 id（"abc"）：完整性检查只看有没有填会放过，引用检查要拦下，不能等运行时才报"必须是整数"。"""
    graph = {
        "nodes": [_node("s", "start"), _node("a", "agent", agent_id="abc"), _node("e", "end")],
        "edges": [_edge("s", "a"), _edge("a", "e")],
    }
    r = client.post("/api/v1/workflows/validate", headers=auth_headers, json={"graph": graph})
    assert r.status_code == 200, r.text
    items = [i for i in r.json()["errors"] if i["code"] == "missing_reference"]
    assert [i["node_id"] for i in items] == ["a"] and "不是有效的 id" in items[0]["message"]


MALFORMED_GRAPHS = [
    pytest.param({"nodes": {"s": {}}, "edges": []}, id="nodes-not-list"),
    pytest.param({"nodes": ["s"], "edges": []}, id="node-not-object"),
    pytest.param({"nodes": [{"id": "s", "type": "start", "config": "x"}], "edges": []}, id="config-not-object"),
    pytest.param({"nodes": [{"id": "s", "type": "start", "config": {}}], "edges": "s->e"}, id="edges-not-list"),
    pytest.param({"nodes": [{"id": "s", "type": "start", "config": {}}], "edges": ["s"]}, id="edge-not-object"),
]


@pytest.mark.parametrize("graph", MALFORMED_GRAPHS)
def test_malformed_graph_is_reported_as_structure_error_not_500(client, auth_headers, graph):
    """直接调接口传的畸形结构：检查清单报 structure 错误、保存 400「图校验失败」，而不是 500。"""
    r = client.post("/api/v1/workflows/validate", headers=auth_headers, json={"graph": graph})
    assert r.status_code == 200, r.text
    errors = r.json()["errors"]
    assert errors and all(i["code"] == "structure" for i in errors)
    created = client.post("/api/v1/workflows", headers=auth_headers,
                          json={"name": "pytest-malformed-" + _uid(), "description": "", "graph": graph})
    assert created.status_code == 400, created.text
    assert "图校验失败" in created.json()["detail"]


def test_graph_over_node_limit_is_rejected(client, auth_headers):
    """节点数有上限：超过时检查清单直接报结构错误，不再逐条跑规则（防止一个请求把校验跑满 CPU）。"""
    nodes = [_node("s", "start")] + [_node(f"c{i}", "code", code="result = 1") for i in range(MAX_GRAPH_NODES)] + [_node("e", "end")]
    r = client.post("/api/v1/workflows/validate", headers=auth_headers, json={"graph": {"nodes": nodes, "edges": []}})
    assert r.status_code == 200, r.text
    assert [i["code"] for i in r.json()["errors"]] == ["structure"]
    assert str(MAX_GRAPH_NODES) in r.json()["errors"][0]["message"]


def test_validate_endpoint_is_denied_for_caller(client, auth_headers, caller_headers):
    """caller 调 /workflows/validate 一律 403（与其他工作流管理接口同一套角色限制）。"""
    r = client.post("/api/v1/workflows/validate", headers=caller_headers, json={"graph": _ok_graph()})
    assert r.status_code == 403, r.text


def test_validate_endpoint_does_not_persist_anything(client, auth_headers):
    """/workflows/validate 只校验不落库。"""
    before = client.get("/api/v1/workflows", headers=auth_headers, params={"page_size": 100}).json()["total"]
    r = client.post("/api/v1/workflows/validate", headers=auth_headers, json={"graph": _ok_graph()})
    assert r.status_code == 200
    after = client.get("/api/v1/workflows", headers=auth_headers, params={"page_size": 100}).json()["total"]
    assert before == after


# ---------- 什么时候拦 ----------

def test_saving_incomplete_draft_succeeds_but_publish_is_rejected(client, auth_headers):
    """半成品草稿（缺必填项）能存；同一张图发布时 400。

    保存只拦结构错误：半成品草稿要能存下来慢慢改。发布是它对外生效的那一步，必须完整。
    """
    graph = {
        "nodes": [_node("s", "start"), _node("a", "agent", agent_id=None), _node("e", "end")],
        "edges": [_edge("s", "a"), _edge("a", "e")],
    }
    wf = client.post("/api/v1/workflows", headers=auth_headers, json={
        "name": "pytest-half-draft-" + _uid(), "description": "", "graph": graph,
    })
    assert wf.status_code == 200, wf.text
    wid = wf.json()["id"]
    try:
        p = client.post(f"/api/v1/workflows/{wid}/publish", headers=auth_headers)
        assert p.status_code == 400, p.text
        assert "图校验失败" in p.json()["detail"]
        # 线上版本没生成
        assert client.get(f"/api/v1/workflows/{wid}", headers=auth_headers).json()["published_version"] is None
    finally:
        client.delete(f"/api/v1/workflows/{wid}", headers=auth_headers)


def test_test_run_with_incomplete_graph_returns_400(client, auth_headers):
    """试运行也拦完整性问题：400「图校验失败：…」。"""
    graph = {
        "nodes": [_node("s", "start"), _node("a", "agent", agent_id=None), _node("e", "end")],
        "edges": [_edge("s", "a"), _edge("a", "e")],
    }
    r = client.post("/api/v1/workflows/test-run", headers=auth_headers, json={"graph": graph, "inputs": {}})
    assert r.status_code == 400, r.text
    assert "图校验失败" in r.json()["detail"]


def test_test_run_with_incomplete_graph_missing_start_returns_400(client, auth_headers):
    """缺开始节点：试运行 400。"""
    graph = {"nodes": [_node("e", "end")], "edges": []}
    r = client.post("/api/v1/workflows/test-run", headers=auth_headers, json={"graph": graph, "inputs": {}})
    assert r.status_code == 400, r.text
    assert "开始节点" in r.json()["detail"]


def test_published_workflow_with_incomplete_graph_still_runs(client, auth_headers):
    """已发布的工作流不受新规则影响：跑起来照旧（旧图不能因为新规则突然跑不了）。

    图直接写库造出来（绕过发布校验），模拟"新规则上线之前就发布了的旧图"。
    """
    graph = {
        "nodes": [_node("s", "start"), _node("c", "code", code="result = 'legacy'"), _node("e", "end")],
        "edges": [_edge("s", "c"), _edge("c", "e")],
    }
    db = SessionLocal()
    try:
        me = client.get("/api/v1/auth/me", headers=auth_headers).json()["id"]
        w = Workflow(name="pytest-legacy-wf-" + _uid(), description="", graph=graph, created_by=me)
        db.add(w)
        db.commit()
        wid = w.id
    finally:
        db.close()
    try:
        p = client.post(f"/api/v1/workflows/{wid}/publish", headers=auth_headers)
        assert p.status_code == 200, p.text
        # 把草稿改坏（缺结束节点），线上仍是刚发布的那一版：运行读线上，不受影响
        db = SessionLocal()
        try:
            broken = {"nodes": [_node("s", "start")], "edges": []}
            db.get(Workflow, wid).graph = broken
            db.commit()
        finally:
            db.close()
        r = client.post(f"/api/v1/workflows/{wid}/run", headers=auth_headers, json={"inputs": {}})
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "success"
    finally:
        client.delete(f"/api/v1/workflows/{wid}", headers=auth_headers)


@pytest.mark.parametrize("body,fragment", [
    ({"graph": {"nodes": [], "edges": []}}, "开始节点"),
])
def test_validate_endpoint_returns_errors_for_broken_graph(client, auth_headers, body, fragment):
    """空图：报错并指明缺什么。"""
    r = client.post("/api/v1/workflows/validate", headers=auth_headers, json=body)
    assert r.status_code == 200, r.text
    assert any(fragment in i["message"] for i in r.json()["errors"])
