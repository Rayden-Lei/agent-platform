"""定时任务触发记录（docs/15 OP-12）：每次触发留痕 + 跨进程去重兜底。

为什么要这张表
--------------
定时任务是无人值守的：任务不存在、已停用、创建人失效、错过触发这些"没跑"的情况，
此前只在服务端日志里留一行，页面上完全看不见。这里把每一次触发（成功 / 失败 / 跳过 / 错过）
都落成一条 `schedule_fires`，定时任务抽屉的"触发记录"页签读它。

去重
----
cron 触发进入执行前先插一条 `status=running` 的记录，靠部分唯一索引
`(schedule_id, fire_at) WHERE trigger = 'cron'` 做跨进程去重：本地与服务器共用库时
两个进程会在同一分钟各触发一次，第二个进程的 `ON CONFLICT DO NOTHING` 插不进去，
函数返回 None，调用方直接放弃本次执行 —— 只有一行记录、只建一个运行。
manual（立即执行）不参与去重，每次点击都真的插一条。

会话与事务
----------
本模块的读写各自开短会话、立即提交，与 scheduler 里执行工作流的那条长事务隔离：
工作流执行中途回滚不会连带抹掉触发记录；异常分支先 rollback 运行事务再写触发记录的终态。
调用方负责兜住异常（写记录失败不能让定时任务本身崩掉）。
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.core.exceptions import BizError
from app.core.pagination import PageParams, paginate
from app.db.models import ScheduleFire, ScheduledJob
from app.db.session import SessionLocal
from app.core import alerts

logger = logging.getLogger(__name__)

# 触发方式：cron 定时触发 / manual 立即执行（点"立即执行"按钮）
TRIGGERS = ("cron", "manual")
# 状态：running 执行中 / succeeded 成功 / failed 失败 / skipped 已跳过 / missed 错过
STATUSES = ("running", "succeeded", "failed", "skipped", "missed")


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def truncate_to_minute(moment: datetime) -> datetime:
    """把时刻截到分钟（保留原时区）：cron 的最小粒度就是分钟，同一分钟内的多次触发是同一次计划触发。

    按传入时刻的墙钟截断：cron 按配置时区解释，计划时刻也带该时区，
    在它自己的时区里截到分钟才是用户看到的"应触发时刻"。
    """
    return moment.replace(second=0, microsecond=0)


def start_fire(schedule_id: int, trigger: str, fire_at: datetime) -> int | None:
    """插一条 `running` 的触发记录，返回 id。

    cron 与同任务同分钟的既有记录冲突时返回 None（别的进程已经触发了这一分钟）；
    manual 不参与唯一约束，永远能插进去。写库失败向上抛，由调用方决定如何降级。
    """
    db = SessionLocal()
    try:
        stmt = (
            pg_insert(ScheduleFire)
            .values(schedule_id=schedule_id, trigger=trigger, fire_at=fire_at, status="running")
            # 不指定冲突目标：本表只有 cron 分片这一个唯一索引，捕获任何冲突即可。
            # 用 ON CONFLICT DO NOTHING 而不是捕获 IntegrityError：后者会把整条事务置为失败状态，
            # 必须回滚整个会话才能继续，写记录的成本会连累已经做完的工作。
            .on_conflict_do_nothing()
            .returning(ScheduleFire.id)
        )
        fire_id = db.execute(stmt).scalar_one_or_none()
        db.commit()
        return fire_id
    finally:
        db.close()


def finish_fire(fire_id: int, status: str, reason: str | None = None, run_id: int | None = None) -> None:
    """把触发记录写回终态，并记 finished_at；run_id 关联到这次真的建出来的运行记录。

    记录不存在（被保留期清掉、或去重冲突后不该再写）只记 warning，不抛 ——
    调用方多半正在收尾一条运行，不应该因为辅助记录没了而失败。
    """
    db = SessionLocal()
    try:
        fire = db.get(ScheduleFire, fire_id)
        if fire is None:
            logger.warning("触发记录 %s 已不存在，跳过终态写回（status=%s）", fire_id, status)
            return
        schedule_id = fire.schedule_id
        fire.status = status
        fire.reason = reason
        fire.run_id = run_id
        fire.finished_at = now_utc()
        db.commit()
    finally:
        db.close()
    # 失败 / 跳过写站内告警（docs/15 OP-11）：提交之后、独立短会话，失败只记 ERROR，不影响触发记录本身
    if status in ("failed", "skipped"):
        alerts.schedule_fire(schedule_id, status, reason)


def _record_not_run(schedule_id: int, fire_at: datetime, status: str, reason: str) -> int | None:
    """记一条"这次 cron 计划没有执行"的终态记录（missed / skipped），返回 id。

    与正常 cron 触发共用同一个唯一约束：同一分钟已经有一条触发记录（别的进程跑过 / 已经记过）时
    ON CONFLICT DO NOTHING 返回 None，不重复记 —— 调用方据此判断这一分钟是否已有人处理。
    """
    db = SessionLocal()
    try:
        stmt = (
            pg_insert(ScheduleFire)
            .values(schedule_id=schedule_id, trigger="cron", fire_at=fire_at, status=status,
                    reason=reason, finished_at=now_utc())
            .on_conflict_do_nothing()
            .returning(ScheduleFire.id)
        )
        fire_id = db.execute(stmt).scalar_one_or_none()
        db.commit()
        return fire_id
    finally:
        db.close()


def record_missed(schedule_id: int, fire_at: datetime, reason: str) -> int | None:
    """错过触发（超出 misfire_grace_time，APScheduler 放弃了这次）：status=missed。冲突返回 None。

    插入成功才写告警：冲突说明这一分钟已有人处理过（别的进程跑过 / 已记过），不重复告警。
    """
    fire_id = _record_not_run(schedule_id, fire_at, "missed", reason)
    if fire_id is not None:
        alerts.schedule_fire(schedule_id, "missed", reason)
    return fire_id


def record_skipped(schedule_id: int, fire_at: datetime, reason: str) -> int | None:
    """计划触发被拦下没有执行（如上一次还没跑完、max_instances=1）：status=skipped。冲突返回 None。

    插入成功才写告警（口径同 record_missed）。
    """
    fire_id = _record_not_run(schedule_id, fire_at, "skipped", reason)
    if fire_id is not None:
        alerts.schedule_fire(schedule_id, "skipped", reason)
    return fire_id


def link_run(fire_id: int, run_id: int) -> None:
    """把触发记录关联到事后才建出来的运行（错过触发留的 failed 运行）。记录已不存在时什么都不做。"""
    db = SessionLocal()
    try:
        db.query(ScheduleFire).filter(ScheduleFire.id == fire_id).update(
            {ScheduleFire.run_id: run_id}, synchronize_session=False)
        db.commit()
    finally:
        db.close()


def _to_dict(fire: ScheduleFire) -> dict:
    return {
        "id": fire.id, "trigger": fire.trigger,
        "fire_at": fire.fire_at.isoformat() if fire.fire_at else None,
        "status": fire.status, "reason": fire.reason, "run_id": fire.run_id,
        "created_at": fire.created_at.isoformat() if fire.created_at else None,
        "finished_at": fire.finished_at.isoformat() if fire.finished_at else None,
    }


def list_fires(db: Session, schedule_id: int, params: PageParams, status: str | None = None) -> dict:
    """按触发时刻倒序分页列出某任务的触发记录；任务不存在 404。

    排序固定 fire_at desc, id desc（时间相同时按 id 兜底），与页签上的展示顺序一致；
    status 的合法取值由路由层的 Literal 约束（其他值 422）。
    """
    if db.get(ScheduledJob, schedule_id) is None:
        raise BizError(404, "定时任务不存在")
    query = db.query(ScheduleFire).filter(ScheduleFire.schedule_id == schedule_id)
    if status:
        query = query.filter(ScheduleFire.status == status)
    page = paginate(query.order_by(ScheduleFire.fire_at.desc(), ScheduleFire.id.desc()), params)
    page["items"] = [_to_dict(row) for row in page["items"]]
    return page
