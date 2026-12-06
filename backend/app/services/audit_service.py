import json
from collections.abc import Iterator
from datetime import datetime

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.audit import record_audit
from app.core.csv_export import CSV_BOM, csv_line
from app.core.exceptions import BizError
from app.core.pagination import PageParams, SortParams, apply_sort, paginate
from app.core.sql_like import contains_pattern
from app.db.models import AuditLog
from app.db.session import SessionLocal

SORTABLE = {"id": AuditLog.id, "created_at": AuditLog.created_at}

# 服务端导出（docs/15 OP-05）：超过上限要求缩小筛选，避免一次导出把内存与带宽打满。
# 上限是模块常量（测试可 monkeypatch）；分批大小只影响每次查询的行数，不改变导出内容。
EXPORT_MAX_ROWS = 10000
EXPORT_BATCH = 500
EXPORT_HEADERS = ("ID", "时间", "用户", "用户ID", "动作", "资源", "资源ID", "IP", "详情")
# 详情列是整段 JSON，单行过长会撑爆表格；截断后以 … 结尾，完整内容仍在审计列表里看
EXPORT_DETAIL_MAX = 2000


def _filtered(db: Session, action: str | None = None, resource: str | None = None, username: str | None = None,
              user_id: int | None = None, resource_id: int | None = None, ip: str | None = None,
              created_from: datetime | None = None, created_to: datetime | None = None):
    """列表与导出共用的过滤条件：精确过滤 + username 包含匹配（% / _ 按字面量）+ 时间左闭右开区间。"""
    query = db.query(AuditLog)
    if action:
        query = query.filter(AuditLog.action == action)
    if resource:
        query = query.filter(AuditLog.resource == resource)
    if username:
        query = query.filter(AuditLog.username.ilike(contains_pattern(username), escape="\\"))
    if user_id is not None:
        query = query.filter(AuditLog.user_id == user_id)
    if resource_id is not None:
        query = query.filter(AuditLog.resource_id == resource_id)
    if ip:
        query = query.filter(AuditLog.ip == ip)
    if created_from is not None:
        query = query.filter(AuditLog.created_at >= created_from)
    if created_to is not None:
        query = query.filter(AuditLog.created_at < created_to)
    return query


def list_audit_logs(db: Session, params: PageParams, action: str | None = None, resource: str | None = None, username: str | None = None,
                    user_id: int | None = None, resource_id: int | None = None, ip: str | None = None,
                    created_from: datetime | None = None, created_to: datetime | None = None,
                    sort: SortParams | None = None) -> dict:
    """分页查询审计日志：action / resource / user_id / resource_id / ip 精确过滤，username 包含匹配（字面量），
    时间左闭右开区间；默认按时间倒序。"""
    query = _filtered(db, action, resource, username, user_id, resource_id, ip, created_from, created_to)
    return paginate(apply_sort(query, sort, SORTABLE, [AuditLog.id.desc()]), params, lambda a: {
        "id": a.id, "user_id": a.user_id, "username": a.username, "action": a.action, "resource": a.resource,
        "resource_id": a.resource_id, "detail": a.detail, "ip": a.ip,
        "created_at": a.created_at.isoformat() if a.created_at else None,
    })


def _detail_text(detail: dict | None) -> str:
    """详情列的 JSON 文本：中文不转义（导出给人看），超过上限截断并以 … 结尾。"""
    text = json.dumps(detail or {}, ensure_ascii=False)
    return text[:EXPORT_DETAIL_MAX] + "…" if len(text) > EXPORT_DETAIL_MAX else text


def _export_row(a: AuditLog) -> list:
    return [
        a.id,
        a.created_at.isoformat() if a.created_at else None,
        a.username, a.user_id, a.action, a.resource, a.resource_id, a.ip,
        _detail_text(a.detail),
    ]


def _export_query(db: Session, filters: dict, id_max: int):
    """导出用的查询：列表同款筛选 + 只取开始导出那一刻已有的行（id <= id_max）。

    计数在写导出审计之前、流式查询在之后：不封顶的话，筛选能匹配到时（如按导出人筛选）文件里会多出
    本次导出自己写的那条审计，导出过程中新写入的审计也会混进来，行数与审计里记的 rows 对不上。
    """
    return _filtered(db, **filters).filter(AuditLog.id <= id_max)


def _export_stream(filters: dict, id_max: int, sort: SortParams | None) -> Iterator[str]:
    """流式产出 CSV 文本：UTF-8 BOM + 表头 + 逐行。

    必须自己开 SessionLocal：StreamingResponse 的生成器在路由返回后才开始消费，此时请求作用域的
    db 已被 Depends 关闭。yield_per 分批取行，避免把 1 万行 ORM 对象一次性读进内存。
    """
    db = SessionLocal()
    try:
        query = apply_sort(_export_query(db, filters, id_max), sort, SORTABLE, [AuditLog.id.desc()])
        yield CSV_BOM + csv_line(EXPORT_HEADERS)
        for row in query.yield_per(EXPORT_BATCH):
            yield csv_line(_export_row(row))
    finally:
        db.close()


def _audit_filters(filters: dict) -> dict:
    """审计 detail.filters：只记非空条件，时间转 ISO 串（JSON 可序列化）。"""
    out = {}
    for key, value in filters.items():
        if value is None or value == "" or value is False:
            continue
        out[key] = value.isoformat() if isinstance(value, datetime) else value
    return out


def export_audit_logs_csv(db: Session, user, *, action: str | None = None, resource: str | None = None,
                          username: str | None = None, user_id: int | None = None, resource_id: int | None = None,
                          ip: str | None = None, created_from: datetime | None = None, created_to: datetime | None = None,
                          sort: SortParams | None = None) -> Iterator[str]:
    """按与列表完全相同的筛选导出 CSV（docs/15 OP-05），返回流式文本生成器。

    在返回生成器前完成三件事：按同一筛选计数并校验上限、校验排序白名单、写导出审计。
    顺序不能反 —— 计数超限要能返回 400，生成器一旦开始 yield，响应头已发出，再抛 BizError 前端只会看到断流。
    """
    filters = {
        "action": action, "resource": resource, "username": username, "user_id": user_id,
        "resource_id": resource_id, "ip": ip, "created_from": created_from, "created_to": created_to,
    }
    # 快照上界在写导出审计之前取；表是空的时取 0，什么都不导（id 从 1 开始）
    id_max = db.query(func.max(AuditLog.id)).scalar() or 0
    base = _export_query(db, filters, id_max)
    total = base.order_by(None).count()
    if total > EXPORT_MAX_ROWS:
        raise BizError(400, f"导出超过 {EXPORT_MAX_ROWS} 行（当前 {total} 行），请缩小筛选范围")
    # 排序字段不在白名单时在流式开始前报 400（apply_sort 会抛 BizError）；生成器里再算一次只做排序
    apply_sort(base, sort, SORTABLE, [AuditLog.id.desc()])
    record_audit(db, user, "export", "audit_log", None, detail={"rows": total, "filters": _audit_filters(filters)})
    return _export_stream(filters, id_max, sort)
