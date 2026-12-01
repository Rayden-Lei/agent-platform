"""运行记录收尾回归用例。

覆盖历史缺陷：started_at/finished_at/latency_ms 从未写入；定时任务未传 thread_id 抛错后被吞、
运行永远 running；对话被客户端中断后运行永远 running。
"""
import pytest

from app.core.scheduler import _run_scheduled_job
from app.db.models import Conversation, Message, Run
from tests.conftest import publish_workflow
from tests.fakes import seed_conversation
from app.db.session import SessionLocal
from app.services import chat_service, run_service

START_END_GRAPH = {
    "nodes": [{"id": "s", "type": "start", "config": {"variables": [{"name": "input", "type": "text", "description": ""}]}}, {"id": "e", "type": "end", "config": {}}],
    "edges": [{"from": "s", "to": "e"}],
}

# code 节点主动抛异常，用来验证失败路径同样能收尾
FAILING_GRAPH = {
    "nodes": [
        {"id": "s", "type": "start", "config": {"variables": [{"name": "input", "type": "text", "description": ""}]}},
        {"id": "boom", "type": "code", "config": {"code": "raise ValueError('boom-from-pytest')"}},
        {"id": "e", "type": "end", "config": {}},
    ],
    "edges": [{"from": "s", "to": "boom"}, {"from": "boom", "to": "e"}],
}

# 每年 1 月 1 日 0 点，测试过程中不会被调度器真的触发
NEVER_SOON_CRON = "0 0 1 1 *"


def _create_workflow(client, auth_headers, graph, name):
    """建工作流并**发布**（FR-075：保存是草稿，运行/定时任务只读线上版本，未发布一律 403）。"""
    res = client.post("/api/v1/workflows", headers=auth_headers, json={"name": name, "description": "", "graph": graph})
    assert res.status_code == 200, res.text
    publish_workflow(client, auth_headers, res.json()["id"])
    return res.json()["id"]


def _create_schedule(client, auth_headers, wid, name):
    res = client.post("/api/v1/schedules", headers=auth_headers, json={
        "name": name, "workflow_id": wid, "cron": NEVER_SOON_CRON, "input": {"input": "x"},
    })
    assert res.status_code == 200, res.text
    return res.json()["id"]


def _runs_of_workflow(client, auth_headers, wid):
    return client.get(f"/api/v1/runs?workflow_id={wid}", headers=auth_headers).json()["items"]


def test_workflow_run_success_writes_timing(client, auth_headers):
    wid = _create_workflow(client, auth_headers, START_END_GRAPH, "pytest-run-timing")
    try:
        r = client.post(f"/api/v1/workflows/{wid}/run", headers=auth_headers, json={"inputs": {"input": "hello"}})
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "success"

        detail = client.get(f"/api/v1/runs/{r.json()['run_id']}", headers=auth_headers).json()
        assert detail["status"] == "success"
        assert detail["started_at"] is not None
        assert detail["finished_at"] is not None
        assert detail["finished_at"] >= detail["started_at"]
        assert detail["latency_ms"] >= 0
    finally:
        client.delete(f"/api/v1/workflows/{wid}", headers=auth_headers)


def test_workflow_run_failure_is_finalized(client, auth_headers):
    wid = _create_workflow(client, auth_headers, FAILING_GRAPH, "pytest-run-failure")
    try:
        r = client.post(f"/api/v1/workflows/{wid}/run", headers=auth_headers, json={"inputs": {"input": "hello"}})
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "failed"
        assert "boom-from-pytest" in r.json()["error"]

        detail = client.get(f"/api/v1/runs/{r.json()['run_id']}", headers=auth_headers).json()
        assert detail["status"] == "failed"
        assert "boom-from-pytest" in detail["error"]
        assert detail["finished_at"] is not None
    finally:
        client.delete(f"/api/v1/workflows/{wid}", headers=auth_headers)


def test_scheduled_job_run_is_finalized(client, auth_headers):
    wid = _create_workflow(client, auth_headers, START_END_GRAPH, "pytest-sched-ok")
    sid = None
    try:
        sid = _create_schedule(client, auth_headers, wid, "pytest-sched-ok")
        _run_scheduled_job(sid)

        runs = _runs_of_workflow(client, auth_headers, wid)
        assert len(runs) == 1
        assert runs[0]["status"] == "success"
        assert runs[0]["finished_at"] is not None
        assert (runs[0]["source"], runs[0]["schedule_id"]) == ("schedule", sid)  # 来源与任务都是列（OP-09a）

        sched = next(s for s in client.get("/api/v1/schedules", headers=auth_headers).json()["items"] if s["id"] == sid)
        assert sched["last_run_at"] is not None
        assert (sched["last_run_id"], sched["last_run_status"]) == (runs[0]["id"], "success")
    finally:
        if sid:
            client.delete(f"/api/v1/schedules/{sid}", headers=auth_headers)
        client.delete(f"/api/v1/workflows/{wid}", headers=auth_headers)


def test_runs_filter_by_schedule_id_separates_jobs_on_same_workflow(client, auth_headers):
    """同一工作流挂两个定时任务：按 schedule_id 只列本任务触发的运行。
    此前定时任务抽屉只能按 workflow_id + source=schedule 过滤，两个任务的运行混在一起（docs/09 第 4 节）。"""
    wid = _create_workflow(client, auth_headers, START_END_GRAPH, "pytest-sched-filter")
    sids: list[int] = []
    try:
        sids = [_create_schedule(client, auth_headers, wid, f"pytest-sched-filter-{i}") for i in range(2)]
        for sid in sids:
            _run_scheduled_job(sid)

        mixed = client.get(f"/api/v1/runs?workflow_id={wid}&source=schedule", headers=auth_headers).json()
        assert mixed["total"] == 2  # 旧口径：两个任务混在一起
        for sid in sids:
            page = client.get(f"/api/v1/runs?schedule_id={sid}", headers=auth_headers).json()
            assert page["total"] == 1
            assert page["items"][0]["schedule_id"] == sid

        # 没有运行的任务 id：空页而不是报错；非整数 422
        none = client.get(f"/api/v1/runs?schedule_id={max(sids) + 10_000_000}", headers=auth_headers)
        assert (none.status_code, none.json()["total"], none.json()["items"]) == (200, 0, [])
        assert client.get("/api/v1/runs?schedule_id=abc", headers=auth_headers).status_code == 422
    finally:
        for sid in sids:
            client.delete(f"/api/v1/schedules/{sid}", headers=auth_headers)
        client.delete(f"/api/v1/workflows/{wid}", headers=auth_headers)


def test_scheduled_job_failure_marks_run_failed(client, auth_headers):
    wid = _create_workflow(client, auth_headers, FAILING_GRAPH, "pytest-sched-fail")
    sid = None
    try:
        sid = _create_schedule(client, auth_headers, wid, "pytest-sched-fail")
        _run_scheduled_job(sid)  # 不得抛出：异常要落到 run.error 而不是冒泡到调度器

        runs = _runs_of_workflow(client, auth_headers, wid)
        assert len(runs) == 1
        assert runs[0]["status"] == "failed"
        assert "boom-from-pytest" in runs[0]["error"]
        assert runs[0]["finished_at"] is not None

        sched = next(s for s in client.get("/api/v1/schedules", headers=auth_headers).json()["items"] if s["id"] == sid)
        assert sched["last_run_at"] is not None
    finally:
        if sid:
            client.delete(f"/api/v1/schedules/{sid}", headers=auth_headers)
        client.delete(f"/api/v1/workflows/{wid}", headers=auth_headers)


def test_scheduled_job_disabled_is_skipped(client, auth_headers):
    wid = _create_workflow(client, auth_headers, START_END_GRAPH, "pytest-sched-disabled")
    sid = None
    try:
        sid = _create_schedule(client, auth_headers, wid, "pytest-sched-disabled")
        t = client.post(f"/api/v1/schedules/{sid}/toggle", headers=auth_headers)
        assert t.status_code == 200 and t.json()["is_enabled"] is False

        _run_scheduled_job(sid)
        assert _runs_of_workflow(client, auth_headers, wid) == []
    finally:
        if sid:
            client.delete(f"/api/v1/schedules/{sid}", headers=auth_headers)
        client.delete(f"/api/v1/workflows/{wid}", headers=auth_headers)


def test_finalize_run_is_idempotent_and_rejects_non_final(client, auth_headers):
    me = client.get("/api/v1/auth/me", headers=auth_headers).json()
    db = SessionLocal()
    run = None
    try:
        run = run_service.create_run(db, "workflow", me["id"], input_data={"input": "pytest"}, source="ui")
        assert run.started_at is not None

        assert run_service.finalize_run(db, run, "success", output={"output": 1}) is True
        assert run.finished_at is not None and run.latency_ms >= 0

        # 二次收尾不得覆盖首次结果
        assert run_service.finalize_run(db, run, "failed", error="late") is False
        db.refresh(run)
        assert run.status == "success" and run.error is None

        with pytest.raises(ValueError):
            run_service.finalize_run(db, run, "awaiting_review")
    finally:
        if run is not None:
            db.delete(run)
            db.commit()
        db.close()


def test_chat_cancel_finalizes_run_once(client, auth_headers):
    """客户端中断：部分回答落库、运行置为 cancelled；重复收尾不重复写消息。"""
    me = client.get("/api/v1/auth/me", headers=auth_headers).json()
    db = SessionLocal()
    seeded = None
    run = None
    try:
        # 会话必须绑归属对象（DB 的 ck_conversations_kind），连同最少的模型 + 智能体一起造
        seeded = seed_conversation(db, me["id"], "pytest-cancel")
        conv = seeded.conv
        run = run_service.create_run(db, "chat", me["id"], agent_id=seeded.agent_id, input_data={"message": "hi"}, source="chat")

        assert chat_service.finalize_cancelled_chat(db, run.id, conv.id, "部分回答", [], {}, []) is True
        db.refresh(run)
        assert run.status == "cancelled"
        assert run.output == {"content": "部分回答"}
        assert run.finished_at is not None

        assert chat_service.finalize_cancelled_chat(db, run.id, conv.id, "部分回答", [], {}, []) is False
        msgs = db.query(Message).filter(Message.conversation_id == conv.id).all()
        assert [m.content for m in msgs] == ["部分回答"]
    finally:
        if run is not None:
            db.delete(run)
        db.commit()
        if seeded is not None:
            seeded.drop(db)  # 会话、消息、智能体、模型整组清掉（agents.model_id 是 RESTRICT）
        db.close()
