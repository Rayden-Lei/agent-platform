"""系统管理路由：运行状态查询、运行时可调参数。本模块仅允许 admin / developer 角色访问，改参数仅 admin。"""

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, StrictBool, StrictFloat, StrictInt
from sqlalchemy.orm import Session

from app.core.deps import require_roles
from app.core.request_context import has_valid_real_ip
from app.db.models import User
from app.db.session import get_db
from app.services import settings_service, system_service

router = APIRouter(prefix="/system", tags=["system"])


class SystemSettingsIn(BaseModel):
    """`{values: {key: 数字 | 布尔 | null}}`，null 表示删掉覆盖值、回到 .env 默认。

    用严格类型：不接受 `"4"` 这类字符串 —— 参数被写成字符串却静默生效，比直接报错更难查
    （值会走 _coerce 被夹成默认值，表现是"我明明改了却没变"）。
    数字类参数收到 true/false、开关类参数收到数字，由服务层按各参数的 kind 拒绝（400）。
    """

    values: dict[str, StrictBool | StrictInt | StrictFloat | None]


@router.get("/status")
def system_status(request: Request, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """运行状态与降级项。含依赖可用性，属运维信息，不对 caller 与 API Key 开放。
    本次请求是否带合法的 X-Real-IP 在这里判定后传给服务层，用于"代理有没有覆写来源"的自检（docs/15 PB-07）。"""
    return system_service.get_system_status(db, real_ip_header=has_valid_real_ip(request.headers))


@router.get("/settings")
def list_system_settings(db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """运行时可调参数清单：每项带规格（范围、默认值）、当前值与来源（default = .env，db = 页面改过）。"""
    return settings_service.list_settings(db)


@router.put("/settings")
def update_system_settings(data: SystemSettingsIn, db: Session = Depends(get_db), user: User = Depends(require_roles("admin"))):
    """批量修改参数（幂等：同样的值重复提交结果一致）。越界或未知键整批 400；成功返回修改后的完整清单。对下一篇开始处理的文档生效。"""
    return settings_service.update_settings(db, user, data.values)
