"""审计日志查询路由。仅 admin 角色可访问，按操作 / 资源 / 用户名 / 用户 / 资源 ID / IP / 时间区间过滤，支持按筛选导出 CSV。"""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.core.deps import require_roles
from app.core.pagination import PageParams, SortParams, page_params, sort_params, time_range
from app.db.models import User
from app.db.session import get_db
from app.services import audit_service

router = APIRouter(prefix="/audit-logs", tags=["audit"])


@router.get("")
def list_audit_logs(
    params: PageParams = Depends(page_params),
    sort: SortParams = Depends(sort_params),
    action: str | None = Query(None, max_length=64),
    resource: str | None = Query(None, max_length=64),
    username: str | None = Query(None, max_length=64, description="用户名包含匹配（% 与 _ 按字面量）"),
    user_id: int | None = Query(None, description="按操作者用户 ID 精确过滤"),
    resource_id: int | None = Query(None),
    ip: str | None = Query(None, max_length=64),
    created_from: datetime | None = Query(None, description="时间下界（含），ISO 8601 带时区"),
    created_to: datetime | None = Query(None, description="时间上界（不含），ISO 8601 带时区"),
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("admin")),
):
    """审计日志列表（分页），支持按操作类型、资源、用户名、用户 ID、资源 ID、IP、时间区间过滤；sort 可选 id / created_at。"""
    created_from, created_to = time_range(created_from, created_to)
    return audit_service.list_audit_logs(db, params, action, resource, username, user_id, resource_id, ip,
                                         created_from, created_to, sort)


@router.get("/export")
def export_audit_logs(
    sort: SortParams = Depends(sort_params),
    action: str | None = Query(None, max_length=64),
    resource: str | None = Query(None, max_length=64),
    username: str | None = Query(None, max_length=64, description="用户名包含匹配（% 与 _ 按字面量）"),
    user_id: int | None = Query(None, description="按操作者用户 ID 精确过滤"),
    resource_id: int | None = Query(None),
    ip: str | None = Query(None, max_length=64),
    created_from: datetime | None = Query(None, description="时间下界（含），ISO 8601 带时区"),
    created_to: datetime | None = Query(None, description="时间上界（不含），ISO 8601 带时区"),
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("admin")),
):
    """按与列表相同的筛选导出 CSV（docs/15 OP-05）：不分页，超过上限 400；导出本身写审计。

    返回 UTF-8 带 BOM 的流式 CSV（Excel 直接打开不乱码），列含详情 JSON。
    生成器自己开数据库会话，见 audit_service._export_stream。
    """
    created_from, created_to = time_range(created_from, created_to)
    stream = audit_service.export_audit_logs_csv(
        db, user, action=action, resource=resource, username=username, user_id=user_id,
        resource_id=resource_id, ip=ip, created_from=created_from, created_to=created_to, sort=sort,
    )
    filename = f"audit-logs-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}.csv"
    return StreamingResponse(stream, media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="{filename}"'})
