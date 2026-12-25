"""工具调用记录路由（docs/15 RS-09）。只读，AD。

单独一个资源而不是挂在 /tools/{id} 下面：工具页按工具看、运行详情按运行看，查的是同一份数据。
"""
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.deps import require_roles
from app.core.pagination import PageParams, page_params, time_range
from app.db.models import User
from app.db.session import get_db
from app.services import tool_call_service
from app.services.dialog_access import viewer_of

router = APIRouter(prefix="/tool-calls", tags=["tool-calls"])


@router.get("")
def list_calls(
    params: PageParams = Depends(page_params),
    tool_id: int | None = Query(None, description="只看某个工具"),
    run_id: int | None = Query(None, description="只看某次运行"),
    status: Literal["success", "failed", "denied"] | None = Query(None),
    source: Literal["chat", "api_key", "share", "debug", "workflow", "schedule", "admin_test"] | None = Query(None),
    started_from: datetime | None = Query(None, description="调用时间下界（含），ISO 8601 带时区"),
    started_to: datetime | None = Query(None, description="调用时间上界（不含），ISO 8601 带时区"),
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("admin", "developer")),
):
    """分页列出工具调用，新的在前。developer 看不到别人智能体对话里的内容：参数、结果、错误为空，content_hidden 为真（D-14）。"""
    started_from, started_to = time_range(started_from, started_to)
    return tool_call_service.list_calls(db, params, viewer_of(user), tool_id=tool_id, run_id=run_id, status=status,
                                        source=source, started_from=started_from, started_to=started_to)
