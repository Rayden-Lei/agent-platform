"""工具调用记录与用量（docs/15 RS-09）：分页查明细、按工具汇总。写入在 tools/call_log.py，这里只读。"""
from datetime import datetime

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.pagination import PageParams, paginate
from app.db.models import Run, Tool, ToolCall
from app.services import dialog_access, stats_service

# 工具列表上"最近好不好用"的观察窗口
RECENT_DAYS = 7


def _row(c: ToolCall, hidden: bool) -> dict:
    """参数、结果、错误都可能带出对话原文（错误里常有带查询参数的完整地址），不能看的一并置空，其余照给。"""
    return {
        "id": c.id, "tool_id": c.tool_id, "tool_name": c.tool_name, "source": c.source, "run_id": c.run_id, "agent_id": c.agent_id,
        "status": c.status, "duration_ms": c.duration_ms, "started_at": c.started_at.isoformat(),
        "arguments": None if hidden else c.arguments, "result": None if hidden else c.result,
        "error": None if hidden else c.error, "content_hidden": hidden,
    }


def _hidden_ids(db: Session, viewer: dialog_access.Viewer, calls: list[ToolCall]) -> set[int]:
    """这一页里不能看内容的记录 id，口径与运行记录、模型调用日志一致（docs/15 D-14）。

    工具页测试是开发者自己填的参数，不算对话，都能看；其余来源挂不到运行上的（运行已被清理）说不清是谁的对话，只给管理员看。
    """
    if viewer.sees_all:
        return set()
    run_ids = {c.run_id for c in calls if c.run_id is not None}
    existing = {row[0] for row in db.query(Run.id).filter(Run.id.in_(run_ids)).all()} if run_ids else set()
    unreadable = dialog_access.hidden_run_ids(db, viewer, list(existing)) | (run_ids - existing)
    return {c.id for c in calls if c.source != "admin_test" and (c.run_id is None or c.run_id in unreadable)}


def list_calls(db: Session, params: PageParams, viewer: dialog_access.Viewer, *, tool_id: int | None = None,
               run_id: int | None = None, status: str | None = None, source: str | None = None,
               started_from: datetime | None = None, started_to: datetime | None = None) -> dict:
    """分页列出调用记录，新的在前。"""
    query = db.query(ToolCall)
    if tool_id is not None:
        query = query.filter(ToolCall.tool_id == tool_id)
    if run_id is not None:
        query = query.filter(ToolCall.run_id == run_id)
    if status:
        query = query.filter(ToolCall.status == status)
    if source:
        query = query.filter(ToolCall.source == source)
    if started_from is not None:
        query = query.filter(ToolCall.started_at >= started_from)
    if started_to is not None:
        query = query.filter(ToolCall.started_at < started_to)
    page = paginate(query.order_by(ToolCall.id.desc()), params)
    hidden = _hidden_ids(db, viewer, page["items"])
    page["items"] = [_row(c, c.id in hidden) for c in page["items"]]
    return page


def _operational(db: Session, columns: tuple, since: datetime):
    """正式使用产生的调用：工具页测试、装配页调试、工作流试运行都不算（与 run_service.operational_only 同一口径，D-05），
    否则正在配置、反复试错的工具会显得很不稳定。运行记录已被清理的仍计入。"""
    return (db.query(*columns).outerjoin(Run, Run.id == ToolCall.run_id)
            .filter(ToolCall.started_at >= since, ToolCall.run_id.isnot(None), ToolCall.source != "debug",
                    func.coalesce(Run.source, "") != "debug"))


def tool_usage(db: Session, days: int, tool_id: int | None = None) -> dict:
    """按工具汇总：调用数、失败、拒绝、成功率、平均与 P95 耗时、最近一次调用。只返回有过调用的工具；没有调用时成功率为 null。"""
    since, _ = stats_service._window(days)
    query = _operational(db, (
        ToolCall.tool_id, func.max(Tool.name), func.count(ToolCall.id),
        func.count(ToolCall.id).filter(ToolCall.status == "failed"), func.count(ToolCall.id).filter(ToolCall.status == "denied"),
        func.avg(ToolCall.duration_ms), func.percentile_cont(0.95).within_group(ToolCall.duration_ms),
        func.max(ToolCall.started_at),
    ), since).join(Tool, Tool.id == ToolCall.tool_id)
    if tool_id is not None:
        query = query.filter(ToolCall.tool_id == tool_id)
    items = [{
        "tool_id": tid, "tool_name": name, "calls": calls, "failed": failed, "denied": denied,
        "success_rate": round((calls - failed - denied) / calls, 4),
        "avg_duration_ms": round(avg), "p95_duration_ms": round(p95), "last_called_at": last.isoformat(),
    } for tid, name, calls, failed, denied, avg, p95, last in query.group_by(ToolCall.tool_id).order_by(func.count(ToolCall.id).desc(), ToolCall.tool_id).all()]
    return {"days": days, "items": items}


def recent_counts(db: Session, tool_ids: set[int]) -> dict[int, tuple[int, int]]:
    """工具列表用：每个工具近 7 天的 (调用数, 没成功的次数)，与用量汇总同一个时间窗，两处数字对得上。没有调用的不在结果里。"""
    if not tool_ids:
        return {}
    since, _ = stats_service._window(RECENT_DAYS)
    rows = (_operational(db, (ToolCall.tool_id, func.count(ToolCall.id), func.count(ToolCall.id).filter(ToolCall.status != "success")), since)
            .filter(ToolCall.tool_id.in_(tool_ids)).group_by(ToolCall.tool_id).all())
    return {tid: (calls, bad) for tid, calls, bad in rows}
