"""群机器人 webhook 的配置管理（docs/15 OP-11，D-42 选 B）。

分层
----
- 本模块只管 CRUD、校验、审计与"是否还能再建一条"；
- 真正的报文、签名、限流与发送在 app/core/alert_webhook.py（告警事件源在 core，
  按 docs/06 第 1 节 model_gateway / rag 不能调 services，推送因此也必须放 core）。

凭据口径
--------
钉钉的 access_token、企业微信的 key 都在 webhook URL 里，URL 本身就是凭据；签名密钥同理。
两者都加密落库（encrypt_secret），**任何接口都不回传明文**：列表与返回体只有 url_masked
（scheme://host/…+末4位）与 has_secret。审计 detail 也只记"是否改了 url / secret"。
"""
from __future__ import annotations

from urllib.parse import urlsplit

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core import alert_webhook, outbound
from app.core.audit import record_audit
from app.core.exceptions import BizError
from app.core.pagination import PageParams, paginate
from app.core.security import decrypt_secret, encrypt_secret
from app.db.models import AlertWebhook, User

KINDS = {"feishu", "dingtalk", "wecom", "generic"}
SEVERITIES = {"error", "warning", "info"}
# 全平台上限：group 机器人是运维手工配置的少量入口，10 条足够覆盖值班群；
# 没有库约束是因为这是产品口径，不是数据完整性（并发建到 11 条也不该 500）
MAX_WEBHOOKS = 10


def _mask_url(url: str) -> str:
    """对外只给 scheme://host/…+原 URL 末 4 位：host 让管理员认出是哪个群，末 4 位用于区分同一 host 的多个机器人。"""
    parts = urlsplit(url)
    if not parts.hostname:
        return "…" + url[-4:]
    try:
        port = f":{parts.port}" if parts.port else ""
    except ValueError:
        # 存量坏数据：端口不是数字时不要把整个接口打成 500
        port = ""
    return f"{parts.scheme}://{parts.hostname}{port}/…{url[-4:]}"


def _to_dict(w: AlertWebhook) -> dict:
    """对外形态：绝不含 url / secret 明文。"""
    return {
        "id": w.id,
        "name": w.name,
        "kind": w.kind,
        "url_masked": _mask_url(decrypt_secret(w.url_enc)),
        "has_secret": bool(w.secret_enc),
        "min_severity": w.min_severity,
        "is_enabled": w.is_enabled,
        "last_sent_at": w.last_sent_at.isoformat() if w.last_sent_at else None,
        "last_status": w.last_status,
        "last_error": w.last_error,
        "created_at": w.created_at.isoformat() if w.created_at else None,
        "updated_at": w.updated_at.isoformat() if w.updated_at else None,
    }


def _audit_detail(w: AlertWebhook, url_changed: bool, secret_change: str | None) -> dict:
    """审计 detail：只放配置项与"凭据是否变更"，绝不放 URL / 密钥。"""
    return {
        "id": w.id, "name": w.name, "kind": w.kind,
        "min_severity": w.min_severity, "is_enabled": w.is_enabled,
        "url_changed": url_changed,
        **({"secret_changed": secret_change} if secret_change else {}),
    }


def _check_name_taken(db: Session, name: str, exclude_id: int | None = None) -> None:
    """名称唯一（重名 409）：409 比 500 更能说明"改个名字再试"。"""
    query = db.query(AlertWebhook.id).filter(AlertWebhook.name == name)
    if exclude_id is not None:
        query = query.filter(AlertWebhook.id != exclude_id)
    if db.query(query.exists()).scalar():
        raise BizError(409, f"webhook 名称「{name}」已存在")


def _validate_url(url: str) -> None:
    """必须是 https 完整地址，且过出站安全规则（拦内网 / 回环 / 云元数据）。"""
    parts = urlsplit(url.strip())
    if parts.scheme != "https" or not parts.hostname:
        raise BizError(422, "webhook 地址必须是 https:// 开头的完整地址")
    try:
        outbound.check_url(url.strip())
    except outbound.OutboundBlocked as e:
        raise BizError(400, f"webhook 地址不允许访问：{e}") from e


def _normalize_name(name: str) -> str:
    cleaned = name.strip()
    if not cleaned:
        raise BizError(422, "名称不能为空")
    return cleaned


def list_webhooks(db: Session, params: PageParams) -> dict:
    """按 id 升序分页（最多 10 条，一页通常装完）。"""
    query = db.query(AlertWebhook).order_by(AlertWebhook.id.asc())
    return paginate(query, params, _to_dict)


def get_webhook(db: Session, webhook_id: int) -> AlertWebhook:
    w = db.get(AlertWebhook, webhook_id)
    if w is None:
        raise BizError(404, "webhook 不存在")
    return w


def create_webhook(db: Session, data, user: User) -> dict:
    """新建：上限 10 条、名称去空白后唯一、https + 出站校验；url 与 secret 加密落库。"""
    if int(db.query(func.count(AlertWebhook.id)).scalar() or 0) >= MAX_WEBHOOKS:
        raise BizError(400, f"最多配置 {MAX_WEBHOOKS} 个群机器人，请先删除不用的")
    name = _normalize_name(data.name)
    _check_name_taken(db, name)
    url = data.url.strip()
    _validate_url(url)
    # 企业微信群机器人没有签名，secret 传了也忽略，避免管理端以为它在生效
    secret = None if data.kind == "wecom" else (data.secret or None)
    w = AlertWebhook(
        name=name, kind=data.kind, url_enc=encrypt_secret(url),
        secret_enc=encrypt_secret(secret) if secret else None,
        min_severity=data.min_severity, is_enabled=data.is_enabled,
        created_by=user.id,
    )
    db.add(w)
    try:
        db.flush()
    except IntegrityError as e:
        # 并发建同名：库约束是唯一权威，转成与预查一致的 409
        db.rollback()
        raise BizError(409, f"webhook 名称「{name}」已存在") from e
    out = _to_dict(w)
    record_audit(db, user, "create", "alert_webhook", w.id,
                 detail=_audit_detail(w, url_changed=True, secret_change="已设置" if secret else None))
    return out


def update_webhook(db: Session, webhook_id: int, data, user: User) -> dict:
    """更新：只改传了的字段；url 不传保留，secret 不传保留、传 "" 清除、传非空替换。"""
    w = get_webhook(db, webhook_id)
    url_changed = False
    secret_change = None

    if data.name is not None:
        name = _normalize_name(data.name)
        if name != w.name:
            _check_name_taken(db, name, exclude_id=w.id)
            w.name = name
    if data.kind is not None:
        w.kind = data.kind
    if data.url is not None:
        url = data.url.strip()
        _validate_url(url)
        w.url_enc = encrypt_secret(url)
        url_changed = True
    if data.min_severity is not None:
        w.min_severity = data.min_severity
    if data.is_enabled is not None:
        w.is_enabled = data.is_enabled

    if w.kind == "wecom":
        # 企业微信群机器人无签名：即使表单带着 secret 也忽略；切到 wecom 时把旧密钥清掉，
        # 免得 has_secret 一直为 true、运维以为还有签名在生效
        if w.secret_enc:
            w.secret_enc = None
            secret_change = "已清除"
    elif data.secret is not None:
        had = bool(w.secret_enc)
        if data.secret == "":
            w.secret_enc = None
            secret_change = "已清除" if had else None
        else:
            w.secret_enc = encrypt_secret(data.secret)
            secret_change = "已更换"

    try:
        db.flush()
    except IntegrityError as e:
        # 并发改成同一个名字：两边都过了预查，后 flush 的撞唯一约束，与 create 同口径转 409
        db.rollback()
        raise BizError(409, f"webhook 名称「{w.name}」已存在") from e
    out = _to_dict(w)
    record_audit(db, user, "update", "alert_webhook", w.id,
                 detail=_audit_detail(w, url_changed=url_changed, secret_change=secret_change))
    return out


def delete_webhook(db: Session, webhook_id: int, user: User) -> None:
    w = get_webhook(db, webhook_id)
    detail = {"id": w.id, "name": w.name, "kind": w.kind}
    db.delete(w)
    db.flush()
    record_audit(db, user, "delete", "alert_webhook", webhook_id, detail=detail)


def test_webhook(db: Session, webhook_id: int, user: User) -> dict:
    """同步发一条测试消息（单次尝试、5 秒超时、不重试），结果由 core 回写 last_*。"""
    w = get_webhook(db, webhook_id)
    detail = {"id": w.id, "name": w.name, "kind": w.kind}
    # 发送是同步 HTTP（最长 5 秒）：先结束本会话的只读事务把连接还回池，别在等对方响应时占着
    db.commit()
    result = alert_webhook.send_test(webhook_id)
    record_audit(db, user, "test", "alert_webhook", webhook_id, detail=detail)
    return result
