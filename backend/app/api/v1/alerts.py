"""站内告警接口（docs/15 OP-11）：管理端顶栏通知铃铛的列表、未读数与已读。

只对 admin / developer 开放：告警是整个平台级的运维信息，不是某个用户的私有数据；
API Key 一律 403（与其它管理接口同口径，require_roles 默认拒绝 Key 请求）。
"""
from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.deps import require_roles
from app.core.pagination import PageParams, page_params
from app.db.models import User
from app.db.session import get_db
from app.services import alert_service

router = APIRouter(prefix="/alerts", tags=["alerts"])

# 告警级别：error 错误 / warning 警告 / info 提示；其余值 422
Severity = Literal["error", "warning", "info"]


@router.get("")
def list_alerts(
    params: PageParams = Depends(page_params),
    unread_only: bool = Query(False, description="只看当前用户未读的"),
    severity: Severity | None = Query(None, description="按级别筛选"),
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("admin", "developer")),
):
    """告警列表（分页，按最近触发时间倒序）：每项带当前用户的 is_read；可按未读与级别筛选。"""
    return alert_service.list_alerts(db, params, user.id, unread_only, severity)


# 固定路径必须声明在 /{alert_id} 之前（保持与其它模块一致的写法，避免以后加 GET /{id} 时踩坑）
@router.get("/unread-count")
def unread_count(
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("admin", "developer")),
):
    """当前用户未读告警数：顶栏铃铛每 60 秒静默刷新它。"""
    return {"count": alert_service.unread_count(db, user.id)}


@router.post("/read-all")
def read_all(
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("admin", "developer")),
):
    """把当前全部告警标为当前用户已读（幂等）。"""
    alert_service.mark_all_read(db, user.id)
    return {"code": 0, "message": "ok"}


@router.post("/{alert_id}/read")
def read_alert(
    alert_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("admin", "developer")),
):
    """把一条告警标为当前用户已读（幂等）；告警不存在 404。"""
    alert_service.mark_read(db, alert_id, user.id)
    return {"code": 0, "message": "ok"}
