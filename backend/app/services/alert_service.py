"""站内告警的查询、已读与保留期（docs/15 OP-11）。

写告警（事件钩子、去重与静默期）在 app/core/alerts.py：事件源分布在 model_gateway / rag / services 各层，
按 docs/06 第 1 节的依赖方向只能放在 core；这里只管管理端读告警与标已读。

- 列表按 last_at desc, id desc 分页，每项带当前用户的 is_read；
- 未读数单条 SQL，供顶栏铃铛每 60 秒轮询；
- 已读按 (alert_id, user_id) 记录，标已读幂等；
- 保留期：`ALERT_RETENTION_DAYS`（90 天）由每日保留期任务按 `last_at` 分批清理，已读记录随告警级联删除。
"""
from __future__ import annotations

from sqlalchemy import exists, func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.core.exceptions import BizError
from app.core.pagination import PageParams, paginate
from app.db.models import AlertEvent, AlertRead

# 告警保留天数：告警只是排查窗口，过期的按 last_at 清掉（已读记录级联删除）。
# 不放进配置：它不是一个需要按部署调整的参数，写死比多一个环境变量更容易解释。
ALERT_RETENTION_DAYS = 90


def _read_exists(user_id: int):
    """当前用户对某条告警是否已有已读记录（相关子查询，走 alert_reads 主键前缀）。"""
    return exists(select(AlertRead.alert_id).where(
        AlertRead.alert_id == AlertEvent.id, AlertRead.user_id == user_id).correlate(AlertEvent))


def _to_dict(event: AlertEvent, is_read: bool) -> dict:
    return {
        "id": event.id, "rule": event.rule, "severity": event.severity,
        "title": event.title, "detail": event.detail, "link": event.link,
        "occurrences": event.occurrences,
        "first_at": event.first_at.isoformat() if event.first_at else None,
        "last_at": event.last_at.isoformat() if event.last_at else None,
        "is_read": is_read,
    }


def list_alerts(db: Session, params: PageParams, user_id: int,
                unread_only: bool = False, severity: str | None = None) -> dict:
    """按 last_at desc, id desc 分页；每项带当前用户的 is_read；可按未读与级别筛选。"""
    is_read = _read_exists(user_id).label("is_read")
    query = db.query(AlertEvent, is_read)
    if unread_only:
        query = query.filter(~_read_exists(user_id))
    if severity:
        query = query.filter(AlertEvent.severity == severity)
    query = query.order_by(AlertEvent.last_at.desc(), AlertEvent.id.desc())
    return paginate(query, params, lambda row: _to_dict(row[0], bool(row[1])))


def unread_count(db: Session, user_id: int) -> int:
    """当前用户未读告警数：单条 SQL、走 alert_events ⨝ alert_reads 主键，供顶栏每 60 秒轮询。"""
    return int(db.query(func.count(AlertEvent.id)).filter(~_read_exists(user_id)).scalar() or 0)


def mark_read(db: Session, alert_id: int, user_id: int) -> None:
    """标为已读（幂等）：告警不存在 404；重复标已读不报错、不更新 read_at。"""
    if db.get(AlertEvent, alert_id) is None:
        raise BizError(404, "告警不存在")
    db.execute(
        pg_insert(AlertRead).values(alert_id=alert_id, user_id=user_id)
        .on_conflict_do_nothing(index_elements=["alert_id", "user_id"])
    )
    db.commit()


def mark_all_read(db: Session, user_id: int) -> int:
    """把当前全部告警标为当前用户已读（幂等），返回本次新增的已读条数。

    单条 INSERT … SELECT：不把告警 id 拉到内存再逐条插（告警量大时就是 N 次往返）。
    """
    result = db.execute(text("""
        INSERT INTO alert_reads (alert_id, user_id)
        SELECT id, :user_id FROM alert_events
        ON CONFLICT (alert_id, user_id) DO NOTHING
    """), {"user_id": user_id})
    db.commit()
    return int(result.rowcount or 0)
