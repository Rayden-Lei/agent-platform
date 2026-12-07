"""定时任务触发记录（docs/15 OP-12）：每次触发留痕 + 跨进程去重。

为什么单独测：跳过（任务停用 / 没有创建者）、错过触发此前只在服务端日志里留一行，
页面上完全看不见；共用库的多进程还会把同一分钟的任务各跑一遍。本文件逐条验证
schedule_fires 的写入、去重、状态回写、接口分页筛选与保留期清理。

工作流执行打桩（那是 workflow_service 的测试范围），这里只验调度侧与记录侧的编排。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from apscheduler.events import EVENT_JOB_MAX_INSTANCES, EVENT_JOB_MISSED, JobExecutionEvent, JobSubmissionEvent

from app.config import settings
from app.core import scheduler
from app.core.exceptions import BizError
from app.db.models import Run, ScheduleFire, ScheduledJob, User, Workflow
from app.db.session import SessionLocal
from app.services import retention_service, schedule_fire_service

FIXED_NOW = datetime(2026, 12, 7, 10, 30, 15, tzinfo=timezone.utc)


@pytest.fixture
def db():
    s = SessionLocal()
    try:
        yield s
    finally:
        s.close()


@pytest.fixture
def admin(db):
    return db.query(User).filter(User.username == "admin").first()


@pytest.fixture
def workflow(db, admin):
    """一个空工作流（调度只要求能取到线上版本，不真的执行）。"""
    wf = Workflow(name="pytest-sched-fire-wf-" + uuid.uuid4().hex[:6], description="",
                  graph={"nodes": [], "edges": []}, created_by=admin.id)
    db.add(wf)
    db.commit()
    yield wf
    # 删任务会级联删触发记录；先删运行，再删任务，最后删工作流
    for job in db.query(ScheduledJob).filter(ScheduledJob.workflow_id == wf.id).all():
        db.delete(job)
    db.commit()
    for run in db.query(Run).filter(Run.workflow_id == wf.id).all():
        db.delete(run)
    db.commit()
    db.delete(wf)
    db.commit()


@pytest.fixture
def job(db, admin, workflow):
    def _make(**kw) -> ScheduledJob:
        sj = ScheduledJob(
            name=kw.get("name", "pytest-sched-fire-" + uuid.uuid4().hex[:6]),
            workflow_id=workflow.id, user_id=kw.get("user_id", admin.id),
            cron=kw.get("cron", "0 9 * * *"), input=kw.get("input", {}),
            is_enabled=kw.get("is_enabled", True),
        )
        db.add(sj)
        db.commit()
        return sj

    return _make


def _fires(db, job_id: int) -> list[ScheduleFire]:
    db.expire_all()
    return db.query(ScheduleFire).filter(ScheduleFire.schedule_id == job_id).order_by(ScheduleFire.id).all()


def _runs(db, job_id: int) -> list[Run]:
    db.expire_all()
    return db.query(Run).filter(Run.schedule_id == job_id).order_by(Run.id).all()


def _live():
    from app.runtime.workflow_config import WorkflowRunConfig

    return WorkflowRunConfig(workflow_id=1, version=1, name="pytest-wf", description="",
                             graph={"nodes": []})


def _freeze_now(monkeypatch, moment: datetime = FIXED_NOW) -> None:
    monkeypatch.setattr(schedule_fire_service, "now_utc", lambda: moment)


def _patch_success(monkeypatch):
    from app.services import run_service

    monkeypatch.setattr(scheduler, "resolve_live_config", lambda *a, **kw: _live())
    calls: list[int] = []

    def _fake_execute(db_, workflow_id, version, initial, run, role=None):  # noqa: ARG001
        # 真实的 execute_workflow 会收尾运行记录，这里照做：否则运行永远停在 running
        run_service.finalize_run(db_, run, "success")
        calls.append(1)
        return {"status": "success"}

    monkeypatch.setattr(scheduler.workflow_service, "execute_workflow", _fake_execute)
    return calls


# --------------------------------------------------------------------------- 去重

def test_cron_same_minute_runs_once(db, job, monkeypatch):
    """同一分钟对同一任务触发两次：只有一条记录、只建一个运行（跨进程去重的核心）。"""
    _freeze_now(monkeypatch)
    calls = _patch_success(monkeypatch)
    sj = job()

    scheduler._run_scheduled_job(sj.id)
    scheduler._run_scheduled_job(sj.id)

    fires = _fires(db, sj.id)
    assert len(fires) == 1, f"同一分钟应只有一条触发记录，实际 {len(fires)} 条"
    assert fires[0].trigger == "cron"
    assert fires[0].status == "succeeded"
    assert fires[0].finished_at is not None
    assert len(_runs(db, sj.id)) == 1, "去重后不能建第二个运行"
    assert len(calls) == 1, "去重后不能真的执行第二次"


def _cron_at(utc_moment: datetime) -> str:
    """把某个 UTC 时刻写成"每天这一分钟"的 cron：cron 按 SCHEDULE_TIMEZONE 解释，测试环境不一定是上海。"""
    local = utc_moment.astimezone(ZoneInfo(settings.SCHEDULE_TIMEZONE))
    return f"{local.minute} {local.hour} * * *"


def test_late_start_dedupes_by_scheduled_time(db, job, monkeypatch):
    """同一次计划触发：一个进程准点开始、另一个在宽限内延迟到下一分钟才开始，也只能跑一次。

    触发时刻要按任务的 cron 反推"不晚于现在的最近一次计划时刻"；若取"开始执行的时刻截到分钟"，
    延迟的那次会落进下一分钟，唯一约束拦不住，同一次计划跑两遍（宽限调大到 60 秒以上时必现）。
    """
    monkeypatch.setattr(settings, "SCHEDULE_MISFIRE_GRACE_SECONDS", 120)
    calls = _patch_success(monkeypatch)
    scheduled = datetime(2026, 12, 7, 10, 30, tzinfo=timezone.utc)
    sj = job(cron=_cron_at(scheduled))

    _freeze_now(monkeypatch, scheduled + timedelta(seconds=1))
    scheduler._run_scheduled_job(sj.id)
    _freeze_now(monkeypatch, scheduled + timedelta(seconds=70))
    scheduler._run_scheduled_job(sj.id)

    fires = _fires(db, sj.id)
    assert [f.fire_at for f in fires] == [scheduled], "延迟开始的那次也是同一次计划触发"
    assert len(_runs(db, sj.id)) == 1
    assert len(calls) == 1


def test_manual_runs_twice_without_dedup(db, job, monkeypatch):
    """立即执行不去重：连点两次就该跑两次、两条记录。"""
    _freeze_now(monkeypatch)
    calls = _patch_success(monkeypatch)
    sj = job()

    scheduler._run_scheduled_job(sj.id, force=True)
    scheduler._run_scheduled_job(sj.id, force=True)

    fires = _fires(db, sj.id)
    assert len(fires) == 2
    assert all(f.trigger == "manual" for f in fires)
    assert len(_runs(db, sj.id)) == 2
    assert len(calls) == 2


# --------------------------------------------------------------------------- 跳过与失败

def test_disabled_cron_fire_is_skipped(db, job, monkeypatch):
    """停用任务的 cron 触发：记 skipped + 中文原因，不建运行。"""
    _freeze_now(monkeypatch)
    sj = job(is_enabled=False)

    scheduler._run_scheduled_job(sj.id)

    fires = _fires(db, sj.id)
    assert len(fires) == 1
    assert fires[0].status == "skipped"
    assert "已停用" in (fires[0].reason or "")
    assert fires[0].run_id is None
    assert _runs(db, sj.id) == []


def test_job_without_creator_is_skipped(db, job, monkeypatch):
    """没有有效创建者：记 skipped，不建运行（runs.user_id 非空）。"""
    _freeze_now(monkeypatch)
    sj = job(user_id=None)

    scheduler._run_scheduled_job(sj.id)

    fires = _fires(db, sj.id)
    assert len(fires) == 1
    assert fires[0].status == "skipped"
    assert "创建者" in (fires[0].reason or "")
    assert _runs(db, sj.id) == []


def test_unpublished_workflow_is_failed_and_linked(db, job, monkeypatch):
    """工作流不可运行：记 failed，run_id 指到那条 failed 运行，原因与运行 error 同一句。"""

    def _boom(db_, wf_id):
        raise BizError(400, "工作流未发布")

    monkeypatch.setattr(scheduler, "resolve_live_config", _boom)
    sj = job()

    scheduler._run_scheduled_job(sj.id)

    runs = _runs(db, sj.id)
    fires = _fires(db, sj.id)
    assert len(runs) == 1 and runs[0].status == "failed"
    assert len(fires) == 1
    assert fires[0].status == "failed"
    assert fires[0].run_id == runs[0].id
    assert fires[0].reason == runs[0].error
    assert "工作流不可运行" in (fires[0].reason or "")


def test_exception_midway_marks_fire_failed(db, job, monkeypatch):
    """执行中途抛异常：触发记录置 failed、原因写「定时任务执行异常」，不能留在 running。"""
    monkeypatch.setattr(scheduler, "resolve_live_config", lambda *a, **kw: _live())

    def _boom(*a, **kw):
        raise RuntimeError("执行炸了")

    monkeypatch.setattr(scheduler.workflow_service, "execute_workflow", _boom)
    sj = job()

    scheduler._run_scheduled_job(sj.id)

    fires = _fires(db, sj.id)
    assert len(fires) == 1
    assert fires[0].status == "failed"
    assert fires[0].reason == "定时任务执行异常"
    assert fires[0].finished_at is not None
    runs = _runs(db, sj.id)
    assert len(runs) == 1 and runs[0].status == "failed"


def test_successful_fire_links_run(db, job, monkeypatch):
    """正常执行完：succeeded，run_id 指向那条成功的运行。"""
    _patch_success(monkeypatch)
    sj = job()

    scheduler._run_scheduled_job(sj.id)

    runs = _runs(db, sj.id)
    fires = _fires(db, sj.id)
    assert len(runs) == 1 and runs[0].status == "success"
    assert len(fires) == 1
    assert fires[0].status == "succeeded"
    assert fires[0].run_id == runs[0].id
    assert fires[0].reason is None


def _patch_run_outcome(monkeypatch, status: str) -> None:
    """替身 execute_workflow：把运行停在给定状态（不写 error），模拟待审核、取消等非成功结局。"""
    monkeypatch.setattr(scheduler, "resolve_live_config", lambda *a, **kw: _live())

    def _fake_execute(db_, workflow_id, version, initial, run, role=None):  # noqa: ARG001
        run.status = status
        db_.commit()
        return {"status": status}

    monkeypatch.setattr(scheduler.workflow_service, "execute_workflow", _fake_execute)


def test_awaiting_review_fire_is_not_failed(db, job, monkeypatch):
    """停在人工审核不是失败：触发本身完成了，审批通过后运行还会变成功，触发记录不能先记成失败。"""
    _patch_run_outcome(monkeypatch, "awaiting_review")
    sj = job()

    scheduler._run_scheduled_job(sj.id)

    fires = _fires(db, sj.id)
    assert len(fires) == 1
    assert fires[0].status == "succeeded"
    assert "人工审核" in (fires[0].reason or "")
    assert fires[0].run_id == _runs(db, sj.id)[0].id


def test_cancelled_run_reason_is_readable(db, job, monkeypatch):
    """运行被取消且没写 error：触发记录记 failed，原因是中文，不是英文状态码。"""
    _patch_run_outcome(monkeypatch, "cancelled")
    sj = job()

    scheduler._run_scheduled_job(sj.id)

    fires = _fires(db, sj.id)
    assert len(fires) == 1
    assert fires[0].status == "failed"
    assert fires[0].reason == "运行已取消"


# --------------------------------------------------------------------------- 错过触发

def _missed_event(job_id: str, scheduled_run_time: datetime) -> JobExecutionEvent:
    return JobExecutionEvent(EVENT_JOB_MISSED, job_id=job_id, jobstore="default", scheduled_run_time=scheduled_run_time)


def test_missed_event_records_single_missed_fire(db, job):
    """错过触发记一条 missed，fire_at 是计划时刻截到分钟，原因带宽限秒数。"""
    sj = job()
    scheduled_at = datetime(2026, 12, 7, 10, 20, 42, tzinfo=timezone.utc)

    scheduler._on_job_missed(_missed_event(str(sj.id), scheduled_at))

    fires = _fires(db, sj.id)
    assert len(fires) == 1
    assert fires[0].status == "missed"
    assert fires[0].trigger == "cron"
    assert fires[0].fire_at == datetime(2026, 12, 7, 10, 20, tzinfo=timezone.utc)
    assert f"超过宽限 {settings.SCHEDULE_MISFIRE_GRACE_SECONDS} 秒" in (fires[0].reason or "")


def test_missed_event_is_deduped_per_minute(db, job):
    """同一分钟重复收到错过事件：唯一约束只留一条。"""
    sj = job()
    scheduled_at = datetime(2026, 12, 7, 10, 20, 42, tzinfo=timezone.utc)

    scheduler._on_job_missed(_missed_event(str(sj.id), scheduled_at))
    scheduler._on_job_missed(_missed_event(str(sj.id), scheduled_at.replace(second=50)))

    assert len(_fires(db, sj.id)) == 1


def test_missed_fire_links_its_failed_run(db, job):
    """错过触发留的 failed 运行要挂到这条触发记录上：页签里点得进去。"""
    sj = job()

    scheduler._on_job_missed(_missed_event(str(sj.id), datetime(2026, 12, 7, 10, 20, 42, tzinfo=timezone.utc)))

    runs = _runs(db, sj.id)
    fires = _fires(db, sj.id)
    assert len(runs) == 1 and runs[0].status == "failed"
    assert len(fires) == 1 and fires[0].status == "missed"
    assert fires[0].run_id == runs[0].id


def test_missed_event_for_handled_slot_adds_no_failed_run(db, job):
    """这一分钟已经有触发记录（别的进程已经跑过）：错过事件不再记，也不再多留一条 failed 运行。"""
    sj = job()
    slot = datetime(2026, 12, 7, 10, 20, tzinfo=timezone.utc)
    _make_fire(db, sj.id, slot, "succeeded")

    scheduler._on_job_missed(_missed_event(str(sj.id), slot.replace(second=42)))

    assert [f.status for f in _fires(db, sj.id)] == ["succeeded"]
    assert _runs(db, sj.id) == []


def _max_instances_event(job_id: str, scheduled_run_time: datetime) -> JobSubmissionEvent:
    return JobSubmissionEvent(EVENT_JOB_MAX_INSTANCES, job_id, "default", [scheduled_run_time])


def test_max_instances_skip_is_recorded(db, job):
    """上一次还没跑完、本次被 max_instances=1 拦下：记一条 skipped（以前只有一行 APScheduler 日志）。"""
    sj = job()
    scheduled_at = datetime(2026, 12, 7, 10, 21, tzinfo=timezone.utc)

    scheduler._on_job_max_instances(_max_instances_event(str(sj.id), scheduled_at))

    fires = _fires(db, sj.id)
    assert len(fires) == 1
    assert fires[0].status == "skipped" and fires[0].trigger == "cron"
    assert fires[0].fire_at == scheduled_at
    assert "上一次执行" in (fires[0].reason or "")
    assert fires[0].finished_at is not None
    assert _runs(db, sj.id) == [], "被拦下不是故障，不建运行"


def test_max_instances_event_ignores_system_jobs(db, job):
    """内置任务（数据保留清理）被拦下不记触发记录。"""
    sj = job()
    scheduler._on_job_max_instances(_max_instances_event(scheduler.RETENTION_JOB_ID, datetime.now(timezone.utc)))
    assert _fires(db, sj.id) == []


def test_missed_event_ignores_system_and_manual_jobs(db, job):
    """系统任务（system:*）与立即执行（manual-*）的错过事件不记触发记录。"""
    sj = job()
    scheduler._on_job_missed(_missed_event(scheduler.RETENTION_JOB_ID, datetime.now(timezone.utc)))
    scheduler._on_job_missed(_missed_event(f"manual-{sj.id}-123.45", datetime.now(timezone.utc)))
    assert _fires(db, sj.id) == []


# --------------------------------------------------------------------------- 接口

def _make_fire(db, schedule_id: int, fire_at: datetime, status: str, *, trigger: str = "cron") -> ScheduleFire:
    fire = ScheduleFire(schedule_id=schedule_id, trigger=trigger, fire_at=fire_at, status=status,
                        reason="pytest", finished_at=datetime.now(timezone.utc))
    db.add(fire)
    db.commit()
    return fire


def test_api_pages_and_filters(client, auth_headers, db, job):
    sj = job()
    base = datetime(2026, 12, 7, 9, 0, tzinfo=timezone.utc)
    _make_fire(db, sj.id, base, "succeeded")
    _make_fire(db, sj.id, base + timedelta(minutes=1), "failed")
    _make_fire(db, sj.id, base + timedelta(minutes=2), "skipped")

    res = client.get(f"/api/v1/schedules/{sj.id}/fires", headers=auth_headers, params={"page": 1, "page_size": 2})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["total"] == 3 and body["page"] == 1 and body["page_size"] == 2
    assert [i["status"] for i in body["items"]] == ["skipped", "failed"], "按 fire_at 倒序"
    assert set(body["items"][0]) == {"id", "trigger", "fire_at", "status", "reason", "run_id", "created_at", "finished_at"}

    page2 = client.get(f"/api/v1/schedules/{sj.id}/fires", headers=auth_headers, params={"page": 2, "page_size": 2})
    assert [i["status"] for i in page2.json()["items"]] == ["succeeded"]

    filtered = client.get(f"/api/v1/schedules/{sj.id}/fires", headers=auth_headers, params={"status": "failed"})
    assert filtered.status_code == 200
    assert [i["status"] for i in filtered.json()["items"]] == ["failed"]


def test_api_rejects_invalid_status(client, auth_headers, db, job):
    sj = job()
    res = client.get(f"/api/v1/schedules/{sj.id}/fires", headers=auth_headers, params={"status": "bogus"})
    assert res.status_code == 422, res.text


def test_api_missing_schedule_is_404(client, auth_headers):
    res = client.get("/api/v1/schedules/999999999/fires", headers=auth_headers)
    assert res.status_code == 404, res.text


def test_api_caller_is_forbidden(client, caller_headers, db, job):
    sj = job()
    res = client.get(f"/api/v1/schedules/{sj.id}/fires", headers=caller_headers)
    assert res.status_code == 403, res.text


# --------------------------------------------------------------------------- 保留期

def test_retention_only_deletes_expired_fires(db, job, monkeypatch):
    """保留期清理只删超过 SCHEDULE_FIRE_RETENTION_DAYS 的记录，新记录保留。"""
    sj = job()
    old = _make_fire(db, sj.id, datetime.now(timezone.utc) - timedelta(days=40), "succeeded")
    fresh = _make_fire(db, sj.id, datetime.now(timezone.utc), "succeeded")
    old_id, fresh_id = old.id, fresh.id
    # created_at 由 server_default 写 now()：手工把旧记录推到保留期之外
    db.query(ScheduleFire).filter(ScheduleFire.id == old_id).update(
        {ScheduleFire.created_at: datetime.now(timezone.utc) - timedelta(days=40)})
    db.commit()
    # 其余表与检查点不是本用例的对象：清空它们的分支，避免在测试库上做无关的大批量删除
    monkeypatch.setattr(retention_service, "_purge_all", _purge_all_except_fires())
    monkeypatch.setattr(retention_service, "_purge_checkpoints", lambda *a, **kw: (0, 0))

    deleted = retention_service.purge_expired()

    assert deleted.get("schedule_fires") == 1, deleted
    check = SessionLocal()
    try:
        assert check.get(ScheduleFire, old_id) is None
        assert check.get(ScheduleFire, fresh_id) is not None
    finally:
        check.close()


def _purge_all_except_fires():
    """包一层 _purge_all：只让 schedule_fires 走真实实现，其余表直接返回 0。"""
    real = retention_service._purge_all

    def _wrapper(db, table, time_column, cutoff):
        if table != "schedule_fires":
            return 0
        return real(db, table, time_column, cutoff)

    return _wrapper
