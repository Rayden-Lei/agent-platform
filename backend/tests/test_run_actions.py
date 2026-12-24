"""运行记录页的取消与重跑、重启后的自动收尾（docs/15 OP-10、WF-05）。"卡住标记失败"在 test_stuck_runs.py。

这几条链路坏了都不报错，只能靠断言结果：
- 取消只改库、正在跑的对话没停下：页面显示"已取消"，模型还在继续花钱，最后又被改回 success；
- 取消先把运行改成 cancelled，执行方随后停下时以为"已经收过尾了"：半截回答与已花的 token 都丢了；
- 启动收尾认错对象：把别的机器、同机其他进程正在跑的运行收成失败。

模型一律用桩（不发网络请求）。
"""
import os
import subprocess
import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from langchain_core.language_models.chat_models import BaseChatModel, generate_from_stream
from langchain_core.messages import AIMessageChunk
from langchain_core.outputs import ChatGenerationChunk

from app.config import settings
from app.core import node
from app.db.models import AuditLog, Run, User
from app.db.session import SessionLocal
from app.services import run_recovery, run_service, share_service
from app.services.chat_runner import CANCELLED_MESSAGE
from app.workflow import cancel as run_cancel
from tests.conftest import publish_workflow
from tests.fakes import seed_conversation
from tests.test_chat_kinds import _use_model_llm, _workflow_chat
from tests.test_chat_regenerate import _events, _model_chat, _rows, make_model  # noqa: F401（make_model 是夹具）
from tests.test_stuck_runs import _seed_checkpoints, checkpoint_rows


@pytest.fixture(autouse=True)
def _clean_cancel_marks():
    """取消标记是进程内全局状态，用例之间必须隔离。"""
    run_cancel.reset()
    yield
    run_cancel.reset()


@pytest.fixture
def make_run():
    """直接造运行记录（要造"别的机器在跑的""早就没人执行的"，create_run 造不出来），用例结束按 id 删掉。"""
    created: list[int] = []

    def _make(**fields) -> int:
        db = SessionLocal()
        try:
            owner = db.query(User).filter(User.username == "admin").first()
            values = {"run_type": "workflow", "user_id": owner.id, "status": "running", "source": "ui", "input": {}, "output": {},
                      "started_at": datetime.now(timezone.utc) - timedelta(seconds=30), **fields}
            run = Run(**values)
            db.add(run)
            db.commit()
            created.append(run.id)
            return run.id
        finally:
            db.close()

    yield _make
    db = SessionLocal()
    try:
        db.query(Run).filter(Run.id.in_(created)).delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()


def _run(run_id: int) -> Run:
    db = SessionLocal()
    try:
        return db.get(Run, run_id)
    finally:
        db.close()


def _audit_count(run_id: int, action: str) -> int:
    db = SessionLocal()
    try:
        return db.query(AuditLog).filter(AuditLog.resource == "run", AuditLog.resource_id == str(run_id), AuditLog.action == action).count()
    finally:
        db.close()


def _dead_pid() -> int:
    """一个刚刚退出、当前确定不存在的进程号。"""
    process = subprocess.Popen(["true"])
    process.wait()
    return process.pid


class CancelledWhileAnswering(BaseChatModel):
    """吐出第一段后，由"另一个人"在运行记录页点取消，再继续吐第二段：第二段不该出现在回答里。"""

    model_row_id: int
    run_ids: list = []

    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        usage = {"input_tokens": 100, "output_tokens": 3, "total_tokens": 103}
        yield ChatGenerationChunk(message=AIMessageChunk(content="前半段", usage_metadata=usage))
        db = SessionLocal()
        try:
            run_id = db.query(Run.id).filter(Run.model_id == self.model_row_id, Run.status == "running").scalar()
            run_service.cancel_run(db, run_id)
            self.run_ids.append(run_id)
        finally:
            db.close()
        yield ChatGenerationChunk(message=AIMessageChunk(content="后半段"))

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        return generate_from_stream(self._stream(messages, stop, run_manager, **kwargs))

    def bind_tools(self, tools, **kwargs):
        return self

    @property
    def _llm_type(self) -> str:
        return "pytest-cancelled-while-answering"


# --------------------------------------------------------------- 1. 取消

def test_cancel_stops_a_streaming_chat_and_keeps_what_was_generated(client, auth_headers, make_model, monkeypatch):  # noqa: F811
    """正在回答的对话被取消：后面的内容不再出现，已生成的半截与已花的 token 都留下，运行停在 cancelled。"""
    llm = CancelledWhileAnswering(model_row_id=make_model["id"])
    _use_model_llm(monkeypatch, llm)
    events = _events(_model_chat(client, auth_headers, make_model["id"], {"message": "讲个长故事"}))

    assert (events[-1]["type"], events[-1]["message"], events[-1]["finished_reason"]) == ("error", CANCELLED_MESSAGE, "interrupted")
    assert "后半段" not in "".join(e.get("content", "") for e in events if e["type"] == "delta")

    run = _run(llm.run_ids[0])
    assert (run.status, run.error) == ("cancelled", run_service.CANCELLED_REASON)
    assert run.output == {"content": "前半段"}
    assert run.token_usage["prompt_tokens"] == 100,"已经花掉的 token 不能因为取消就从账上消失"
    answer = _rows(run.conversation_id)[-1]
    assert (answer.role, answer.status, answer.content, answer.run_id) == ("assistant", "cancelled", "前半段", run.id)
    assert not run_cancel.is_cancelled(run.id), "这一轮结束后标记必须清掉，否则进程里越积越多"


def test_cancelled_message_reaches_share_visitors_as_is():
    """分享访客看到的也得是"被停止"，不能被换成"生成失败，请稍后重试"——两处各写了一份文案，改一处漏一处就会这样。"""
    assert CANCELLED_MESSAGE in share_service.GUEST_SAFE_ERRORS
    assert run_recovery.INTERRUPTED_ANSWER in share_service.GUEST_SAFE_ERRORS


def test_cancel_workflow_chat_during_its_last_node(client, auth_headers, monkeypatch):
    """取消落在最后一个节点执行期间：引擎的"节点开始前"检查点已经过了，这一轮仍然不能被记成正常答完。"""
    from app.services import workflow_chat

    graph = {"nodes": [{"id": "s", "type": "start", "config": {"variables": [{"name": "input", "type": "text", "description": ""}]}},
                       {"id": "e", "type": "end", "config": {"outputs": [{"name": "reply", "ref": "{{start.input}}"}]}}],
             "edges": [{"from": "s", "to": "e"}]}
    wid = client.post("/api/v1/workflows", headers=auth_headers, json={
        "name": "pytest-cancel-wf-chat-" + uuid.uuid4().hex[:6], "description": "", "graph": graph}).json()["id"]
    real_node_step = workflow_chat.node_step

    def _cancel_at_end(graph_, node_id, output):
        if node_id == "e":
            db = SessionLocal()
            try:
                run_service.cancel_run(db, db.query(Run.id).filter(Run.workflow_id == wid, Run.status == "running").scalar())
            finally:
                db.close()
        return real_node_step(graph_, node_id, output)

    monkeypatch.setattr(workflow_chat, "node_step", _cancel_at_end)
    try:
        publish_workflow(client, auth_headers, wid)
        events = _events(_workflow_chat(client, auth_headers, wid, "走一遍"))
        assert (events[-1]["type"], events[-1]["message"]) == ("error", CANCELLED_MESSAGE)
        db = SessionLocal()
        try:
            run = db.query(Run).filter(Run.workflow_id == wid).one()
        finally:
            db.close()
        assert run.status == "cancelled"
        assert [m.status for m in _rows(run.conversation_id)] == ["complete", "cancelled"]
        assert checkpoint_rows(str(run.id)) == {"checkpoints": 0, "checkpoint_blobs": 0, "checkpoint_writes": 0}
    finally:
        client.delete(f"/api/v1/workflows/{wid}", headers=auth_headers)


def test_cancel_endpoint_is_idempotent_and_audited_once(client, auth_headers, make_run):
    """重复点取消：都返回 200，状态与结束时间不变，审计只有一条。"""
    run_id = make_run()
    first = client.post(f"/api/v1/runs/{run_id}/cancel", headers=auth_headers)
    assert (first.status_code, first.json()) == (200, {"run_id": run_id, "status": "cancelled"}), first.text
    finished_at = _run(run_id).finished_at
    assert finished_at is not None and _run(run_id).latency_ms >= 30_000

    again = client.post(f"/api/v1/runs/{run_id}/cancel", headers=auth_headers)
    assert (again.status_code, again.json()["status"]) == (200, "cancelled")
    assert _run(run_id).finished_at == finished_at
    assert _audit_count(run_id, "cancel") == 1
    assert not run_cancel.is_cancelled(run_id), "不是本进程在跑的运行不该留下标记"


@pytest.mark.parametrize("status", ["success", "failed", "awaiting_review"])
def test_cancel_rejects_runs_that_are_not_running(client, auth_headers, make_run, status):
    """已结束的不能被改写成"已取消"；等待审核的要走审核里的"拒绝"，否则审批人点通过时找不到这条运行。"""
    run_id = make_run(status=status)
    res = client.post(f"/api/v1/runs/{run_id}/cancel", headers=auth_headers)
    assert res.status_code == 409, res.text
    assert _run(run_id).status == status


def test_cancel_and_rerun_require_developer(client, caller_headers, make_run):
    """调用者不能动别人的运行：两个接口都 403，状态不变。"""
    run_id = make_run()
    assert client.post(f"/api/v1/runs/{run_id}/cancel", headers=caller_headers).status_code == 403
    assert client.post(f"/api/v1/runs/{run_id}/rerun", headers=caller_headers).status_code == 403
    assert _run(run_id).status == "running"


def test_cancel_and_rerun_unknown_run_is_404(client, auth_headers):
    assert client.post("/api/v1/runs/99999999/cancel", headers=auth_headers).status_code == 404
    assert client.post("/api/v1/runs/99999999/rerun", headers=auth_headers).status_code == 404


def test_batch_cancel_returns_per_item_result(client, auth_headers, make_run):
    running, done = make_run(), make_run(status="success")
    res = client.post("/api/v1/runs/batch", headers=auth_headers, json={"ids": [running, done], "action": "cancel"})
    assert res.status_code == 200, res.text
    assert res.json()["succeeded"] == [running]
    assert [item["id"] for item in res.json()["failed"]] == [done]
    assert (_run(running).status, _run(done).status) == ("cancelled", "success")


# --------------------------------------------------------------- 2. stuck 字段

def test_run_payload_tells_whether_it_is_stuck(client, auth_headers, make_run):
    """页面按这个字段决定给"取消"还是"标记失败"，阈值只在后端有一份。"""
    old = make_run(started_at=datetime.now(timezone.utc) - timedelta(minutes=settings.STUCK_RUN_MINUTES + 1))
    fresh = make_run()
    ended = make_run(status="failed", started_at=datetime.now(timezone.utc) - timedelta(days=3))
    got = {rid: client.get(f"/api/v1/runs/{rid}", headers=auth_headers).json()["stuck"] for rid in (old, fresh, ended)}
    assert got == {old: True, fresh: False, ended: False}


def test_marking_an_old_run_failed_does_not_distort_the_average_duration(client, auth_headers, make_run):
    """卡了 40 天的运行标记失败后，平均耗时与分布不能被它带偏：线上攒着几十条这样的遗留，一起处置时会很明显。"""
    started = datetime.now(timezone.utc) - timedelta(days=40)
    make_run(status="success", started_at=started, finished_at=started + timedelta(seconds=2), latency_ms=2000)
    stuck = make_run(started_at=started)
    assert client.post(f"/api/v1/runs/{stuck}/mark-failed", headers=auth_headers).status_code == 200
    window = {"started_from": (started - timedelta(seconds=1)).isoformat(), "started_to": (started + timedelta(seconds=1)).isoformat()}
    summary = client.get("/api/v1/runs/summary", headers=auth_headers, params=window).json()
    assert (summary["success"], summary["failed"]) == (1, 1)
    assert (summary["avg_latency_ms"], summary["p95_latency_ms"]) == (2000, 2000)
    assert sum(b["count"] for b in summary["latency_buckets"]) == 1


# --------------------------------------------------------------- 3. 重跑

def _wait_final(run_id: int, timeout: float = 20.0) -> Run:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        run = _run(run_id)
        if run.status != "running":
            return run
        time.sleep(0.1)
    raise AssertionError(f"运行 {run_id} 没有在 {timeout} 秒内结束")


def test_rerun_uses_the_same_inputs_on_the_current_version(client, auth_headers):
    """重跑建一条新运行：入参与原来一致、跑当前线上版本、记着是从哪条来的；原来那条不变。"""
    graph = {"nodes": [{"id": "s", "type": "start", "config": {"variables": [{"name": "input", "type": "text", "description": ""}]}},
                       {"id": "e", "type": "end", "config": {"outputs": [{"name": "reply", "ref": "{{start.input}}"}]}}],
             "edges": [{"from": "s", "to": "e"}]}
    created = client.post("/api/v1/workflows", headers=auth_headers, json={
        "name": "pytest-rerun-" + uuid.uuid4().hex[:6], "description": "", "graph": graph}).json()
    wid = created["id"]
    try:
        publish_workflow(client, auth_headers, wid)
        client.post(f"/api/v1/workflows/{wid}/run", headers=auth_headers, json={"inputs": {"input": "原来的入参"}})
        db = SessionLocal()
        try:
            source = db.query(Run).filter(Run.workflow_id == wid).one()
        finally:
            db.close()
        # 改了草稿再发布才会有第二个版本：重跑应当跑它
        graph["nodes"][1]["config"]["outputs"][0]["name"] = "answer"
        updated_at = client.get(f"/api/v1/workflows/{wid}", headers=auth_headers).json()["updated_at"]
        saved = client.put(f"/api/v1/workflows/{wid}", headers=auth_headers, json={
            "name": created["name"], "description": "", "graph": graph, "expected_updated_at": updated_at})
        assert saved.status_code == 200, saved.text
        publish_workflow(client, auth_headers, wid)

        res = client.post(f"/api/v1/runs/{source.id}/rerun", headers=auth_headers)
        assert res.status_code == 202, res.text
        new_id = res.json()["run_id"]
        assert new_id != source.id
        new = _wait_final(new_id)
        assert new.status == "success", new.error
        assert new.input == {"inputs": source.input["inputs"], "rerun_of": source.id}
        assert new.workflow_version > source.workflow_version
        assert _run(source.id).status == "success"
        assert _audit_count(source.id, "rerun") == 1
    finally:
        client.delete(f"/api/v1/workflows/{wid}", headers=auth_headers)


def test_rerun_rejects_what_cannot_be_rerun(client, auth_headers, make_run):
    """对话 400（要在会话里重新生成）、还没结束 409。"""
    assert client.post(f"/api/v1/runs/{make_run(run_type='chat', status='failed')}/rerun", headers=auth_headers).status_code == 400
    db = SessionLocal()
    seeded = seed_conversation(db, db.query(User.id).filter(User.username == "admin").scalar(), "pytest-rerun", kind="workflow")
    try:
        running = make_run(workflow_id=seeded.workflow_id)
        assert client.post(f"/api/v1/runs/{running}/rerun", headers=auth_headers).status_code == 409
        no_inputs = make_run(workflow_id=seeded.workflow_id, status="failed")
        assert client.post(f"/api/v1/runs/{no_inputs}/rerun", headers=auth_headers).status_code == 400
    finally:
        seeded.drop(db)
        db.close()


# --------------------------------------------------------------- 4. 重启后的自动收尾

def test_recover_only_touches_runs_left_by_a_dead_process_on_this_host(client, make_run):
    """只收本机、进程已经不在的。别的机器的、本机还活着的（测试进程自己与它的父进程）、认不出来的、等审核的都不碰。"""
    dead = make_run(node=f"{node.HOST_NAME}/{_dead_pid()}")
    # 容器重启后进程号常常不变：标识和自己一样、但开始得比本进程还早，同样是上一个进程留下的
    same_pid_before_start = make_run(node=node.process_tag(), started_at=node.PROCESS_STARTED_AT - timedelta(minutes=5))
    untouched = {
        "本进程正在跑": make_run(node=node.process_tag(), started_at=datetime.now(timezone.utc)),
        "本机其他进程": make_run(node=f"{node.HOST_NAME}/{os.getppid()}"),
        "别的机器": make_run(node=f"other-host/{_dead_pid()}"),
        "名字是前缀的机器": make_run(node=f"{node.HOST_NAME}-2/{_dead_pid()}"),
        "没有标识的存量": make_run(node=None),
    }
    awaiting = make_run(node=f"{node.HOST_NAME}/{_dead_pid()}", status="awaiting_review")
    _seed_checkpoints(str(dead))

    assert run_recovery.recover_interrupted_runs() >= 2

    for run_id in (dead, same_pid_before_start):
        run = _run(run_id)
        assert (run.status, run.error) == ("failed", run_recovery.INTERRUPTED_REASON)
        assert run.finished_at is not None
    assert checkpoint_rows(str(dead))["checkpoints"] == 0
    assert {name: _run(run_id).status for name, run_id in untouched.items()} == dict.fromkeys(untouched, "running")
    assert _run(awaiting).status == "awaiting_review"


def test_recover_leaves_a_retryable_answer_in_the_conversation(client, make_run):
    """对话被重启打断：会话里补一条"生成失败"的回答，使用者刷新后能看到原因、能重试，而不是只剩一句提问。"""
    db = SessionLocal()
    seeded = seed_conversation(db, db.query(User.id).filter(User.username == "admin").scalar(), "pytest-recover")
    try:
        run_id = make_run(run_type="chat", source="chat", agent_id=seeded.agent_id, conversation_id=seeded.conv_id,
                          node=f"{node.HOST_NAME}/{_dead_pid()}")
        run_recovery.recover_interrupted_runs()
        assert _run(run_id).status == "failed"
        answer = _rows(seeded.conv_id)[-1]
        assert (answer.role, answer.status, answer.error, answer.run_id) == ("assistant", "failed", run_recovery.INTERRUPTED_ANSWER, run_id)
    finally:
        seeded.drop(db)
        db.close()


def test_new_runs_record_which_process_executes_them(client, auth_headers, make_model, monkeypatch):  # noqa: F811
    """没有这个标识，重启后就认不出哪些运行是自己留下的。"""
    from tests.fakes import AnswerModel
    _use_model_llm(monkeypatch, AnswerModel(messages=iter(["好"])))
    done = _events(_model_chat(client, auth_headers, make_model["id"], {"message": "你好"}))[-1]
    assert _run(done["run_id"]).node == node.process_tag()
