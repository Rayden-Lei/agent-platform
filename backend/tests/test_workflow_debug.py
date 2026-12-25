"""工作流编辑器的调试台（docs/15 WF-07，FR-079）：试运行落库、逐节点可查、编辑器内审批与取消、单独运行一个节点。

口径（D-05）：试运行写 source=debug 的运行记录，运营指标与待办不计；图存在 input.graph，
审批续跑接着当时那张图跑，不受之后改画布影响。
"""
from __future__ import annotations

import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.db.models import Run, RunNode, User
from app.db.session import SessionLocal
from app.services import retention_service, workflow_debug
from app.workflow.engine import run_single_node, standalone_node
from tests.conftest import publish_workflow

TEST_RUN = "/api/v1/workflows/test-run"
TEST_NODE = "/api/v1/workflows/test-node"


def _node(node_id: str, node_type: str, title: str | None = None, **config) -> dict:
    return {"id": node_id, "type": node_type, "config": config, **({"title": title} if title else {})}


def _line(*middle: dict) -> dict:
    nodes = [_node("s", "start", variables=[{"name": "q", "type": "text", "description": ""}]), *middle, _node("e", "end")]
    ids = [n["id"] for n in nodes]
    return {"nodes": nodes, "edges": [{"from": a, "to": b} for a, b in zip(ids, ids[1:])]}


ECHO = _line(_node("c", "code", "加后缀", code="result = input + '!'"))
REVIEW = _line(_node("r", "human_review", "主管审批", instruction="看一下"),
               _node("c", "code", code="result = {'判定': input['decision'], '意见': input.get('comment')}"))


@pytest.fixture
def test_run(client, auth_headers):
    """发起试运行并在用例结束后删掉运行记录。"""
    created: list[int] = []

    def _start(graph=ECHO, inputs=None, headers=None, **extra):
        r = client.post(TEST_RUN, headers=headers or auth_headers, json={"graph": graph, "inputs": inputs or {"q": "你好"}, **extra})
        if r.status_code in (200, 202):
            created.append(r.json()["run_id"])
        return r

    yield _start
    db = SessionLocal()
    try:
        db.query(Run).filter(Run.id.in_(created)).delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()


def _wait(client, headers, run_id: int, *statuses: str) -> dict:
    """轮询到指定状态（编辑器就是这么用的）。"""
    for _ in range(100):
        run = client.get(f"/api/v1/runs/{run_id}", headers=headers).json()
        if run["status"] in statuses:
            return run
        time.sleep(0.05)
    raise AssertionError(f"运行 {run_id} 没有变成 {statuses}，现在是 {run['status']}")


# ---------- 试运行落库 ----------

def test_test_run_is_recorded_as_debug_with_node_logs(client, auth_headers, test_run):
    body = test_run().json()
    assert body["status"] == "success" and body["output"] == "你好!"
    run = client.get(f"/api/v1/runs/{body['run_id']}", headers=auth_headers).json()
    assert (run["source"], run["run_type"], run["workflow_id"], run["workflow_version"]) == ("debug", "workflow", None, None)
    assert [(n["node_id"], n["node_title"], n["status"]) for n in run["nodes"]] == [
        ("s", None, "success"), ("c", "加后缀", "success"), ("e", None, "success")]
    assert run["input"] == {"inputs": {"q": "你好"}}  # 草稿图不当成业务输入展示


def test_test_run_can_belong_to_a_workflow_and_stays_out_of_metrics(client, auth_headers, test_run):
    wf = client.post("/api/v1/workflows", headers=auth_headers, json={"name": "pytest-debug-" + uuid.uuid4().hex[:6], "graph": ECHO}).json()
    try:
        run_id = test_run(workflow_id=wf["id"]).json()["run_id"]
        listed = client.get("/api/v1/runs", headers=auth_headers, params={"workflow_id": wf["id"], "source": "debug"}).json()
        assert [r["id"] for r in listed["items"]] == [run_id]
        assert client.get(f"/api/v1/workflows/{wf['id']}", headers=auth_headers).json()["runs_7d"] == 0
    finally:
        client.delete(f"/api/v1/workflows/{wf['id']}", headers=auth_headers)


def test_unknown_workflow_or_bad_input_leaves_no_record(client, auth_headers, test_run):
    db = SessionLocal()
    try:
        before = db.query(Run).count()
        assert test_run(workflow_id=999999999).status_code == 404
        assert test_run(inputs={"nope": 1}).status_code == 400
        assert test_run(graph={"nodes": [], "edges": []}).status_code == 400
        assert db.query(Run).count() == before
    finally:
        db.close()


def test_async_test_run_returns_202_and_can_be_polled(client, auth_headers, test_run):
    r = test_run(response_mode="async")
    assert r.status_code == 202 and set(r.json()) == {"run_id", "status"}
    assert _wait(client, auth_headers, r.json()["run_id"], "success")["output"]["output"] == "你好!"


def test_failed_node_keeps_reason_on_node_and_run(client, auth_headers, test_run):
    body = test_run(graph=_line(_node("c", "code", code="raise ValueError('坏了')"))).json()
    assert body["status"] == "failed" and "坏了" in body["error"]
    nodes = client.get(f"/api/v1/runs/{body['run_id']}", headers=auth_headers).json()["nodes"]
    assert [(n["node_id"], n["status"]) for n in nodes] == [("s", "success"), ("c", "failed")]


def test_running_test_run_can_be_cancelled(client, auth_headers, test_run):
    slow = _line(_node("a", "code", code="import time; time.sleep(1); result = input"), _node("b", "code", code="result = input"))
    run_id = test_run(graph=slow, response_mode="async").json()["run_id"]
    time.sleep(0.2)
    assert client.post(f"/api/v1/runs/{run_id}/cancel", headers=auth_headers).json()["status"] == "cancelled"
    time.sleep(1.5)
    run = client.get(f"/api/v1/runs/{run_id}", headers=auth_headers).json()
    assert run["status"] == "cancelled" and "b" not in [n["node_id"] for n in run["nodes"]]


# ---------- 编辑器内审批 ----------

def test_review_in_editor_continues_with_the_original_graph(client, auth_headers, test_run):
    body = test_run(graph=REVIEW).json()
    assert body["status"] == "awaiting_review" and body["interrupt"]["instruction"] == "看一下"
    pending = client.get("/api/v1/stats/overview", headers=auth_headers).json()["pending"]["awaiting_review"]
    r = client.post(f"{TEST_RUN}/{body['run_id']}/resume", headers=auth_headers, json={"decision": {"decision": "approved", "comment": "可以"}})
    assert r.status_code == 202, r.text
    run = _wait(client, auth_headers, body["run_id"], "success", "failed")
    assert run["output"]["output"] == {"判定": "approved", "意见": "可以"}
    # 试运行的待审核不进工作台待办：批完前后数字不变
    assert client.get("/api/v1/stats/overview", headers=auth_headers).json()["pending"]["awaiting_review"] == pending
    again = client.post(f"{TEST_RUN}/{body['run_id']}/resume", headers=auth_headers, json={"decision": {"decision": "approved"}})
    assert again.status_code == 409


def test_rejecting_in_editor_ends_the_test_run(client, auth_headers, test_run):
    run_id = test_run(graph=REVIEW).json()["run_id"]
    client.post(f"{TEST_RUN}/{run_id}/resume", headers=auth_headers, json={"decision": {"decision": "rejected", "comment": "不行"}})
    assert "不行" in _wait(client, auth_headers, run_id, "cancelled")["error"]


def test_only_the_initiator_can_review(client, auth_headers, developer_headers, test_run):
    run_id = test_run(graph=REVIEW).json()["run_id"]
    r = client.post(f"{TEST_RUN}/{run_id}/resume", headers=developer_headers, json={"decision": {"decision": "approved"}})
    assert r.status_code == 404
    assert client.get(f"/api/v1/runs/{run_id}", headers=auth_headers).json()["status"] == "awaiting_review"


def test_expired_review_is_refused_then_cleaned_up(client, auth_headers, test_run):
    run_id = test_run(graph=REVIEW).json()["run_id"]
    db = SessionLocal()
    try:
        db.query(Run).filter(Run.id == run_id).update({Run.started_at: datetime.now(timezone.utc) - timedelta(minutes=31)})
        db.commit()
        r = client.post(f"{TEST_RUN}/{run_id}/resume", headers=auth_headers, json={"decision": {"decision": "approved"}})
        assert r.status_code == 409 and "30 分钟" in r.json()["detail"]
        now = datetime.now(timezone.utc)
        retention_service._purge_checkpoints(db, now - timedelta(hours=24), now - timedelta(days=7))
        db.expire_all()
        run = db.get(Run, run_id)
        assert (run.status, run.error) == ("cancelled", retention_service.TRIAL_REVIEW_EXPIRED_REASON)
    finally:
        db.close()


def test_formal_entrances_refuse_test_runs(client, auth_headers, test_run):
    """运行记录页的审批与重跑走的是线上版本，接到草稿的试运行上会跑成另一张图。"""
    wf = client.post("/api/v1/workflows", headers=auth_headers, json={"name": "pytest-debug-" + uuid.uuid4().hex[:6], "graph": REVIEW}).json()
    try:
        publish_workflow(client, auth_headers, wf["id"])
        run_id = test_run(graph=REVIEW, workflow_id=wf["id"]).json()["run_id"]
        r = client.post(f"/api/v1/workflows/{wf['id']}/runs/{run_id}/resume", headers=auth_headers, json={"decision": {"decision": "approved"}})
        assert r.status_code == 400 and "编辑器" in r.json()["detail"]
        client.post(f"{TEST_RUN}/{run_id}/resume", headers=auth_headers, json={"decision": {"decision": "rejected"}})
        _wait(client, auth_headers, run_id, "cancelled")
        assert client.post(f"/api/v1/runs/{run_id}/rerun", headers=auth_headers).status_code == 400
    finally:
        client.delete(f"/api/v1/workflows/{wf['id']}", headers=auth_headers)


# ---------- 当时的图 ----------

def test_run_graph_returns_what_was_executed(client, auth_headers, caller_headers, test_run):
    wf = client.post("/api/v1/workflows", headers=auth_headers, json={"name": "pytest-debug-" + uuid.uuid4().hex[:6], "graph": ECHO}).json()
    try:
        publish_workflow(client, auth_headers, wf["id"])
        formal = client.post(f"/api/v1/workflows/{wf['id']}/run", headers=auth_headers, json={"inputs": {"q": "a"}}).json()["run_id"]
        draft = test_run(graph=REVIEW, workflow_id=wf["id"]).json()["run_id"]
        assert client.get(f"/api/v1/runs/{formal}/graph", headers=auth_headers).json() == ECHO
        assert client.get(f"/api/v1/runs/{draft}/graph", headers=auth_headers).json() == REVIEW
        assert client.get(f"/api/v1/runs/{formal}/graph", headers=caller_headers).status_code == 403
        assert client.get("/api/v1/runs/999999999/graph", headers=auth_headers).status_code == 404
    finally:
        client.delete(f"/api/v1/workflows/{wf['id']}", headers=auth_headers)


# ---------- 单独运行一个节点 ----------

def _run_node(client, headers, node: dict, value=None):
    return client.post(TEST_NODE, headers=headers, json={"node": node, "input": value})


def test_single_node_returns_output_without_a_run_record(client, auth_headers):
    db = SessionLocal()
    try:
        before = db.query(Run).count(), db.query(RunNode).count()
        r = _run_node(client, auth_headers, _node("c", "code", code="result = {'长度': len(input)}"), "三个字")
        assert r.status_code == 200, r.text
        body = r.json()
        assert (body["status"], body["output"], body["error"]) == ("success", '{"长度": 3}', None) and body["duration_ms"] >= 0
        assert (db.query(Run).count(), db.query(RunNode).count()) == before
    finally:
        db.close()


def test_single_node_failure_is_a_result_not_an_http_error(client, auth_headers):
    node = _node("c", "code", code="raise ValueError('坏了')", error_handling={"on_error": "default", "default_output": 1})
    body = _run_node(client, auth_headers, node).json()
    assert body["status"] == "failed" and "坏了" in body["error"] and body["output"] is None  # 不被默认输出盖过去


def test_single_condition_uses_the_given_value():
    node = standalone_node(_node("k", "condition", expression="len(output) > 2", input_ref="{{gone}}"))
    assert run_single_node(node, "很长的话")["output"] == "true"
    assert run_single_node(node, "短")["output"] == "false"


@pytest.mark.parametrize("node,fragment", [
    (_node("r", "human_review"), "不能单独运行"),
    (_node("c", "code"), "缺少必填项 code"),
    (_node("t", "tool", tool_name="calculator", args={"expression": "{{start.q}}"}), "start.q"),
    (_node("t", "tool", tool_name="没有这个工具"), "不存在"),
    ({"id": "c", "type": "code", "config": "x"}, "必须是对象"),
])
def test_single_node_rejects_bad_requests(client, auth_headers, node, fragment):
    r = _run_node(client, auth_headers, node, "x")
    assert r.status_code == 400 and fragment in r.json()["detail"], r.text


def test_debug_endpoints_need_developer(client, caller_headers):
    assert client.post(TEST_RUN, headers=caller_headers, json={"graph": ECHO, "inputs": {"q": "a"}}).status_code == 403
    assert _run_node(client, caller_headers, _node("c", "code", code="result = 1")).status_code == 403
    assert client.post(f"{TEST_RUN}/1/resume", headers=caller_headers, json={"decision": {"decision": "approved"}}).status_code == 403
