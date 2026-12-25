"""节点名称与变量引用检查（docs/15 WF-08，FR-079）。

名称：图内不重名、不超长；报错、检查清单、节点日志与对话里的节点卡片都用名称称呼节点，没起名字的退回编号。
引用：指向已删除的节点必须拦下发布（运行时不报错、只会取到空值），指向不在上游 / 没有输出的节点给提示。
"""
from __future__ import annotations

import uuid

import pytest

from app.services import workflow_chat
from app.workflow.validation import check_graph_completeness, node_label, validate_graph


def _node(node_id: str, node_type: str, title: str | None = None, **config) -> dict:
    return {"id": node_id, "type": node_type, "config": config, **({"title": title} if title is not None else {})}


def _edge(src: str, dst: str, when: str | None = None) -> dict:
    return {"from": src, "to": dst, **({"when": when} if when else {})}


def _graph(*middle: dict, edges: list[dict] | None = None, outputs: list[dict] | None = None) -> dict:
    """开始 → middle 依次相连 → 结束。"""
    nodes = [_node("s", "start", "开始", variables=[{"name": "question", "type": "text", "description": "", "default": "x"}]),
             *middle, _node("e", "end", "结束", **({"outputs": outputs} if outputs else {}))]
    ids = [n["id"] for n in nodes]
    return {"nodes": nodes, "edges": edges if edges is not None else [_edge(a, b) for a, b in zip(ids, ids[1:])]}


def _issues(graph: dict) -> list[tuple[str, str]]:
    return [(i["code"], i["level"]) for i in check_graph_completeness(graph)]


# ---------- 名称 ----------

@pytest.mark.parametrize("title,expected", [("查订单", "「查订单」"), ("  查订单 ", "「查订单」"), ("  ", "c"), (None, "c")])
def test_label_uses_title_and_falls_back_to_id(title, expected):
    assert node_label(_node("c", "code", title)) == expected


def test_duplicate_and_overlong_titles_are_structure_errors():
    dup = _graph(_node("a", "code", "整理", code="result = 1"), _node("b", "code", " 整理 ", code="result = 2"))
    assert validate_graph(dup) == ["有多个节点叫「整理」，名称不能重复"]
    long = _graph(_node("a", "code", "长" * 33, code="result = 1"))
    assert validate_graph(long) == [f"节点名称「{'长' * 32}…」超过 32 个字"]
    assert validate_graph(_graph(_node("a", "code", "长" * 32, code="result = 1"))) == []


def test_untitled_nodes_never_collide():
    """存量图的节点都没有名字，不能因为"都是空"被当成重名。"""
    assert validate_graph(_graph(_node("a", "code", code="result = 1"), _node("b", "code", "", code="result = 2"))) == []


def test_non_text_title_is_rejected_with_400(client, auth_headers):
    graph = _graph(_node("a", "code", code="result = 1"))
    graph["nodes"][1]["title"] = 123
    r = client.post("/api/v1/workflows", headers=auth_headers, json={"name": "pytest-title-" + uuid.uuid4().hex[:6], "graph": graph})
    assert r.status_code == 400
    assert "名称必须是文本" in r.json()["detail"]


def test_messages_call_nodes_by_title():
    graph = _graph(_node("node_1764900000000", "code", "整理答案"))
    messages = [i["message"] for i in check_graph_completeness(graph)]
    assert messages == ["code 节点 「整理答案」 缺少必填项 code"]


# ---------- 引用 ----------

@pytest.mark.parametrize("ref", ["{{gone}}", "{{ gone.data.0 }}", "gone"])
def test_reference_to_missing_node_blocks_publish(ref):
    graph = _graph(_node("a", "code", code="result = 1", input_ref=ref))
    assert _issues(graph) == [("broken_reference", "error")]


def test_reference_in_tool_args_and_outputs_are_checked():
    tool = _node("t", "tool", tool_name="x", args={"q": "{{gone.a}}", "plain": "gone", "mixed": "{{a}} 和 {{b}}"})
    assert _issues(_graph(tool)) == [("broken_reference", "error")]  # 普通文本与拼接写法不是引用，不能误报
    assert _issues(_graph(outputs=[{"name": "r", "ref": "{{gone}}"}])) == [("broken_reference", "error")]


def test_reference_to_downstream_or_outputless_node_is_a_warning():
    later = _graph(_node("a", "code", code="result = 1", input_ref="{{b}}"), _node("b", "code", code="result = 2"))
    assert _issues(later) == [("empty_reference", "warning")]
    start_by_id = _graph(_node("a", "code", code="result = 1", input_ref="{{s.question}}"))
    assert _issues(start_by_id) == [("empty_reference", "warning")]


def test_undeclared_start_variable_is_a_warning():
    bad = _graph(_node("a", "code", code="result = 1", input_ref="{{start.qestion}}"))
    assert _issues(bad) == [("undeclared_variable", "warning")]
    good = _graph(_node("a", "code", code="result = 1", input_ref="{{start.question}}"))
    assert _issues(good) == []


def test_loop_body_may_reference_a_node_behind_the_back_edge():
    """循环体引用循环里排在它后面的节点：第二圈起就有值，不能报"不在上游"。"""
    graph = _graph(
        _node("body", "code", code="result = 1", input_ref="{{tail}}"), _node("tail", "code", code="result = 2"),
        _node("loop", "loop", count=2),
        edges=[_edge("s", "body"), _edge("body", "tail"), _edge("tail", "loop"), _edge("loop", "body", "loop"), _edge("loop", "e", "exit")],
    )
    assert _issues(graph) == []


# ---------- 名称出现在哪里 ----------

def test_node_log_keeps_the_title_of_that_run(client, auth_headers):
    """节点日志存名称快照：运行详情能看到名字；改名后旧记录仍是旧名字；没起名字的为空。"""
    graph = _graph(_node("a", "code", "算一下", code="result = 1"), _node("b", "code", code="result = 2"))
    wf = client.post("/api/v1/workflows", headers=auth_headers, json={"name": "pytest-title-" + uuid.uuid4().hex[:6], "graph": graph}).json()
    try:
        assert client.post(f"/api/v1/workflows/{wf['id']}/publish", headers=auth_headers, json={}).status_code == 200
        run = client.post(f"/api/v1/workflows/{wf['id']}/run", headers=auth_headers, json={"inputs": {}}).json()
        assert run["status"] == "success", run
        nodes = client.get(f"/api/v1/runs/{run['run_id']}", headers=auth_headers).json()["nodes"]
        assert [(n["node_id"], n["node_title"]) for n in nodes] == [("s", "开始"), ("a", "算一下"), ("b", None), ("e", "结束")]
    finally:
        client.delete(f"/api/v1/workflows/{wf['id']}", headers=auth_headers)


def test_chat_node_card_prefers_title():
    graph = {"nodes": [_node("t", "tool", "查订单", tool_name="http_query"), _node("u", "tool", tool_name="http_query")]}
    assert workflow_chat.node_step(graph, "t", {})["label"] == "查订单"
    assert workflow_chat.node_step(graph, "u", {})["label"] == "工具·http_query"
