"""用户管理路由。本模块所有接口仅限 admin 角色访问。"""

from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.core.batch import BatchIn, run_batch
from app.core.deps import require_roles
from app.core.pagination import PageParams, SortParams, page_params, sort_params
from app.db.models import User
from app.db.session import get_db
from app.schemas import Page, UserCreate, UserDeleteImpact, UserDetailOut, UserOut, UserUpdate
from app.services import user_service

router = APIRouter(prefix="/users", tags=["users"])


class ResetPasswordIn(BaseModel):
    """管理员重置他人密码。

    长度按 UTF-8 字节校验（bcrypt 硬上限 72 字节），与 UserCreate / ChangePasswordIn 同一口径 ——
    三处都是同一个口令进 hash_password 的入口，任何一个按字符数限长都会在中文口令上 500。
    """

    password: str = Field(min_length=6)
    must_change_password: bool = True  # 默认要求该用户下次登录先改密；管理员可取消（如代用户设好最终密码）

    @field_validator("password")
    @classmethod
    def _password_within_bcrypt_limit(cls, value: str) -> str:
        from app.schemas import _check_password_bytes

        return _check_password_bytes(value)


class UserBatchIn(BatchIn[Literal["enable", "disable", "delete"]]):
    """action 只接受 "enable", "disable", "delete"，其余值 422。"""


@router.get("", response_model=Page[UserOut])
def list_users(
    params: PageParams = Depends(page_params),
    sort: SortParams = Depends(sort_params),
    q: str | None = Query(None, max_length=64, description="用户名模糊匹配"),
    role: Literal["admin", "developer", "caller"] | None = Query(None),
    is_active: bool | None = Query(None),
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("admin")),
):
    """用户列表（分页），支持用户名模糊、角色、启用状态过滤；sort 可选 id / username / created_at。"""
    return user_service.list_users(db, params, q, role, is_active, sort)


@router.post("", response_model=UserOut)
def create_user(data: UserCreate, db: Session = Depends(get_db), user: User = Depends(require_roles("admin"))):
    """新建用户。"""
    return user_service.create_user(db, data, user)


# 固定路径必须声明在 /{user_id} 之前
@router.post("/batch")
def batch_users(data: UserBatchIn, db: Session = Depends(get_db), user: User = Depends(require_roles("admin"))):
    """批量启用 / 停用 / 删除：逐条独立执行并返回成功与失败清单；对自己的停用 / 删除进失败清单。"""
    return run_batch(db, data.unique_ids(), lambda user_id: user_service.apply_batch_action(db, user_id, data.action, user))


@router.put("/{user_id}", response_model=UserOut)
def update_user(user_id: int, data: UserUpdate, db: Session = Depends(get_db), user: User = Depends(require_roles("admin"))):
    """按 ID 更新用户信息（角色 / 启用状态）；不能停用或降级自己。"""
    return user_service.update_user(db, user_id, data, user)


@router.get("/{user_id}/delete-impact", response_model=UserDeleteImpact)
def delete_impact(user_id: int, db: Session = Depends(get_db), user: User = Depends(require_roles("admin"))):
    """删除前的影响预览：{can_delete, is_self, blockers}。只读，不写审计。

    blockers 只列 count>0 的项，kind / label / count 与 409 文案用的是同一张清单。
    """
    return user_service.user_delete_impact(db, user_id, user)


@router.get("/{user_id}", response_model=UserDetailOut)
def get_user_detail(user_id: int, db: Session = Depends(get_db), user: User = Depends(require_roles("admin"))):
    """用户详情：列表项字段 + 最近登录 + 近 30 天用量 + 名下资源（docs/15 OP-13）。"""
    return user_service.user_detail(db, user_id)


@router.post("/{user_id}/reset-password")
def reset_password(user_id: int, data: ResetPasswordIn, db: Session = Depends(get_db), user: User = Depends(require_roles("admin"))):
    """管理员重置用户密码：该用户已登录的会话立即失效；默认要求其下次登录先改密。"""
    user_service.reset_password(db, user_id, data.password, user, data.must_change_password)
    return {"code": 0, "message": "ok"}


@router.delete("/{user_id}")
def delete_user(user_id: int, db: Session = Depends(get_db), user: User = Depends(require_roles("admin"))):
    """按 ID 删除用户；不能删除自己；仍持有配置资源时 409。"""
    user_service.delete_user(db, user_id, user)
    return {"code": 0, "message": "ok"}
