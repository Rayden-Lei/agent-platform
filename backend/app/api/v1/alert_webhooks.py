"""群机器人 webhook 接口（docs/15 OP-11，D-42 选 B）：管理端系统设置「通知」页签。

只对 admin 开放：webhook 地址与密钥都是平台级凭据（钉钉的 access_token、企业微信的 key 就在 URL 里），
不是某个用户的私有配置。developer / caller / API Key 一律 403（require_roles 默认拒收 Key）。

请求 / 响应模型只在本路由用，按 docs/06 第 2 节写在路由文件里；extra="forbid" 让多余字段 422，
而不是被 Pydantic 默认静默忽略（那样前端拼错字段名会"保存成功但没生效"）。
"""
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.core.deps import require_roles
from app.core.pagination import PageParams, page_params
from app.db.models import User
from app.db.session import get_db
from app.services import alert_webhook_service

router = APIRouter(prefix="/alert-webhooks", tags=["alert-webhooks"])

# 类型与级别用 Literal 收窄：非法值 422（与 /alerts 的 severity 同一口径）
Kind = Literal["feishu", "dingtalk", "wecom", "generic"]
Severity = Literal["error", "warning", "info"]


class AlertWebhookIn(BaseModel):
    """新建：url 必须 https（服务层再过出站校验）；secret 可选，企业微信会忽略。"""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=64, description="去首尾空白后唯一")
    kind: Kind
    url: str = Field(min_length=1, max_length=1024)
    secret: str | None = Field(default=None, max_length=256)
    min_severity: Severity = "warning"
    is_enabled: bool = True


class AlertWebhookUpdateIn(BaseModel):
    """更新：全部可选；url 不传 = 保留原值，secret 不传 = 保留、传 "" = 清除、传非空 = 替换。"""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=64)
    kind: Kind | None = None
    url: str | None = Field(default=None, min_length=1, max_length=1024)
    secret: str | None = Field(default=None, max_length=256)
    min_severity: Severity | None = None
    is_enabled: bool | None = None


@router.get("")
def list_webhooks(
    params: PageParams = Depends(page_params),
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("admin")),
):
    """列表（分页，按 id 升序）：只返回 url_masked 与 has_secret，任何明文都不出服务端。"""
    return alert_webhook_service.list_webhooks(db, params)


@router.post("")
def create_webhook(
    data: AlertWebhookIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("admin")),
):
    """新建群机器人：上限 10 条；重名 409；非 https 422；内网地址 400。"""
    return alert_webhook_service.create_webhook(db, data, user)


@router.put("/{webhook_id}")
def update_webhook(
    webhook_id: int,
    data: AlertWebhookUpdateIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("admin")),
):
    """更新配置；url / secret 不传就不会被动到（前端编辑时这两项留空即"不修改"）。"""
    return alert_webhook_service.update_webhook(db, webhook_id, data, user)


@router.delete("/{webhook_id}")
def delete_webhook(
    webhook_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("admin")),
):
    alert_webhook_service.delete_webhook(db, webhook_id, user)
    return {"code": 0, "message": "ok"}


@router.post("/{webhook_id}/test")
def test_webhook(
    webhook_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("admin")),
):
    """同步发一条测试消息（单次尝试、5 秒超时、不重试），返回 {ok, status_code, error}。"""
    return alert_webhook_service.test_webhook(db, webhook_id, user)
