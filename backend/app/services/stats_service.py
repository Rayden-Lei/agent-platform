"""运营统计（页面深度优化）：按天趋势、按模型 / 智能体 / 工作流聚合、工作台概览。

全部在数据库侧聚合，不拉明细行；时间窗按 REPORT_TIMEZONE 切天（库里存 UTC）。
成本口径与 run_service 一致：读运行记录收尾时落库的 cost 快照（改单价不追溯）；workflow 运行没有模型，成本为 0 但计入运行数与 token。
"""
import logging
from datetime import datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import BigInteger, and_, case, cast, func
from sqlalchemy.orm import Session

from app.config import settings
from app.core.exceptions import BizError
from app.db.session import rows_to_dict
from app.db.models import (
    Agent, ApiKey, Conversation, Document, KnowledgeBase, Message, MessageFeedback, ModelConfig, PromptTemplate, Run, ScheduledJob,
    Tool, User, Workflow,
)
from app.model_gateway import breaker
from app.services import api_key_service, run_service, system_service
from app.services.dialog_access import Viewer

logger = logging.getLogger(__name__)


def _tz() -> ZoneInfo:
    return ZoneInfo(settings.REPORT_TIMEZONE)


def _window(days: int) -> tuple[datetime, list[str]]:
    """最近 days 天（含今天）的起点（UTC）与逐日标签（YYYY-MM-DD，业务时区）。"""
    today = datetime.now(_tz()).date()
    start_local = datetime.combine(today - timedelta(days=days - 1), time.min, tzinfo=_tz())
    labels = [(today - timedelta(days=i)).isoformat() for i in range(days - 1, -1, -1)]
    return start_local.astimezone(timezone.utc), labels


def _tokens(key: str):
    return func.coalesce(cast(Run.token_usage[key].astext, BigInteger), 0)


def _status_count(status: str):
    return func.coalesce(func.sum(case((Run.status == status, 1), else_=0)), 0)


def _avg_latency():
    """只对已结束的运行算平均耗时；running / awaiting_review 的 latency_ms 是 0，混进去会把均值拉低。"""
    return func.avg(case((run_service.has_duration(), Run.latency_ms), else_=None))


_METRICS = [
    ("total", func.count(Run.id)),
    ("success", _status_count("success")),
    ("failed", _status_count("failed")),
    ("cancelled", _status_count("cancelled")),
    ("awaiting_review", _status_count("awaiting_review")),
    ("running", _status_count("running")),
    ("prompt_tokens", func.coalesce(func.sum(_tokens("prompt_tokens")), 0)),
    ("completion_tokens", func.coalesce(func.sum(_tokens("completion_tokens")), 0)),
    ("total_tokens", func.coalesce(func.sum(_tokens("total_tokens")), 0)),
]


def _metric_columns():
    return [expr.label(name) for name, expr in _METRICS] + [func.coalesce(func.sum(Run.cost), 0.0).label("cost"), _avg_latency().label("avg_latency_ms")]


def _row_to_metrics(row) -> dict[str, Any]:
    # 标注 dict[str, Any]：这个字典同时装 int（各状态数、token、耗时）、float（成本、成功率）
    # 和 None（没有样本时耗时/成功率是 None）。不标的话推导式会把它推成 dict[str, int]，
    # 后面写 float / None 的几行全报 reportArgumentType。
    data: dict[str, Any] = {name: int(getattr(row, name) or 0) for name, _ in _METRICS}
    data["cost"] = round(float(row.cost or 0.0), 6)
    data["avg_latency_ms"] = int(round(float(row.avg_latency_ms))) if row.avg_latency_ms is not None else None
    finished = data["success"] + data["failed"]
    data["success_rate"] = round(data["success"] / finished, 4) if finished else None
    return data


def _empty_metrics() -> dict[str, Any]:
    # 同上：空窗口的指标字典里 int / float / None 混装，必须显式标成 dict[str, Any]。
    data: dict[str, Any] = {name: 0 for name, _ in _METRICS}
    data.update(cost=0.0, avg_latency_ms=None, success_rate=None)
    return data


def _runs_query(db: Session, since: datetime | None = None, run_type: str | None = None, agent_id: int | None = None,
                workflow_id: int | None = None, api_key_id: int | None = None):
    """统计基础查询：只扫 runs（成本读快照列 cost，无需 JOIN），带可选过滤；不计装配页调试（运营指标口径，D-05）。"""
    query = db.query().select_from(Run).filter(run_service.operational_only())
    if since is not None:
        query = query.filter(Run.started_at >= since)
    if run_type:
        query = query.filter(Run.run_type == run_type)
    if agent_id:
        query = query.filter(Run.agent_id == agent_id)
    if workflow_id:
        query = query.filter(Run.workflow_id == workflow_id)
    if api_key_id:
        query = query.filter(Run.api_key_id == api_key_id)
    return query


def _clamp_days(days: int) -> int:
    return max(1, min(days, settings.STATS_MAX_DAYS))


def daily_runs(db: Session, days: int = 30, run_type: str | None = None, agent_id: int | None = None, workflow_id: int | None = None,
               api_key_id: int | None = None) -> dict:
    """按天的运行数（分状态）、token、成本、平均耗时；没有数据的日期补零，前端直接画图。"""
    days = _clamp_days(days)
    since, labels = _window(days)
    day = func.to_char(func.timezone(settings.REPORT_TIMEZONE, Run.started_at), "YYYY-MM-DD").label("day")
    rows = _runs_query(db, since, run_type, agent_id, workflow_id, api_key_id).add_columns(day, *_metric_columns()).group_by(day).all()
    by_day = {row.day: _row_to_metrics(row) for row in rows}
    return {"days": days, "timezone": settings.REPORT_TIMEZONE, "items": [{"date": label, **by_day.get(label, _empty_metrics())} for label in labels]}


def period_summary(db: Session, days: int, run_type: str | None = None, agent_id: int | None = None, workflow_id: int | None = None,
                   api_key_id: int | None = None) -> dict:
    """时间窗内的汇总指标（一行）。"""
    since, _ = _window(_clamp_days(days))
    row = _runs_query(db, since, run_type, agent_id, workflow_id, api_key_id).add_columns(*_metric_columns()).one()
    return _row_to_metrics(row)


def api_key_usage(db: Session, key_id: int, days: int, user: User) -> dict:
    """按 Key 的用量（docs/15 PB-13）：时间窗汇总 + 按天趋势，数据来自 runs（api_key_id 列），成本读快照。

    行级口径与 Key 管理接口一致：developer 只能看本人创建的 Key，他人的 404（不暴露存在性）。
    此前只有累计 used 与 last_used_at，看不出最近是否在用、失败多不多、花了多少。
    """
    api_key_service.get_visible_key(db, key_id, user)
    daily = daily_runs(db, days, api_key_id=key_id)
    return {"api_key_id": key_id, "days": daily["days"], "timezone": daily["timezone"],
            "summary": period_summary(db, daily["days"], api_key_id=key_id), "items": daily["items"]}


def model_usage(db: Session, days: int = 30, model_id: int | None = None) -> dict:
    """按模型聚合：运行数 / 成功失败 / token / 成本 / 平均耗时（按运行记录上的 model_id 快照，智能体换模型不影响历史归属），
    附引用它的智能体数与熔断状态。用量为 0 的模型也返回。"""
    days = _clamp_days(days)
    since, _ = _window(days)
    query = (
        db.query(ModelConfig.id, ModelConfig.name, ModelConfig.provider, ModelConfig.model_name, ModelConfig.is_enabled, *_metric_columns())
        .select_from(ModelConfig)
        .outerjoin(Run, and_(Run.model_id == ModelConfig.id, Run.started_at >= since))
        .group_by(ModelConfig.id)
        .order_by(func.count(Run.id).desc(), ModelConfig.id)
    )
    if model_id:
        query = query.filter(ModelConfig.id == model_id)
    agents_count = rows_to_dict(db.query(Agent.model_id, func.count(Agent.id)).group_by(Agent.model_id).all())
    breakers = {b["model_id"]: b for b in breaker.status()}
    items = []
    for row in query.all():
        items.append({
            "model_id": row.id, "name": row.name, "provider": row.provider, "model_name": row.model_name, "is_enabled": row.is_enabled,
            "agents_count": int(agents_count.get(row.id, 0)), "breaker": breakers.get(row.id), **_row_to_metrics(row),
        })
    return {"days": days, "items": items}


def _agent_order(expr, order: str, nulls_last: bool = False):
    """统计排序的统一出口：先按白名单字段，再按 Agent.id 兜底保证同值顺序稳定。"""
    ordered = expr.desc() if order == "desc" else expr.asc()
    return ordered.nulls_last() if nulls_last else ordered


def agent_usage(db: Session, days: int = 30, agent_id: int | None = None, *, sort: str = "runs", order: str = "desc",
                limit: int | None = None, mine: bool = False, user: User | None = None) -> dict:
    """按智能体聚合：运行指标 + 时间窗内的会话数与消息数 + 最近运行时间。

    排序 / 限量的扩展（docs/15 OP-19）：sort 走白名单，默认 runs + desc 时与改动前完全一致；
    mine=true 只统计当前用户创建的智能体（工作台"我创建的智能体"卡片用）。
    """
    days = _clamp_days(days)
    since, _ = _window(days)
    # 会话数作为可排序指标：相关子查询（每个智能体一次），仍是单条 SQL，不按行回查
    conversations_expr = (
        db.query(func.count(Conversation.id))
        .filter(Conversation.agent_id == Agent.id, Conversation.created_at >= since)
        .scalar_subquery()
    )
    finished = _status_count("success") + _status_count("failed")
    success_rate_expr = case((finished > 0, _status_count("success") * 1.0 / func.nullif(finished, 0)), else_=None)
    sort_exprs = {
        "runs": func.count(Run.id),
        "success_rate": success_rate_expr,
        "total_tokens": func.coalesce(func.sum(_tokens("total_tokens")), 0),
        "total_cost": func.coalesce(func.sum(Run.cost), 0.0),
        "conversations": conversations_expr,
        "last_run_at": func.max(Run.started_at),
    }
    if sort not in sort_exprs:
        raise ValueError(f"不支持的排序字段: {sort}")
    query = (
        db.query(Agent.id, Agent.name, Agent.status, Agent.model_id, ModelConfig.name.label("model_name"), func.max(Run.started_at).label("last_run_at"), *_metric_columns())
        .select_from(Agent)
        .outerjoin(ModelConfig, ModelConfig.id == Agent.model_id)
        .outerjoin(Run, and_(Run.agent_id == Agent.id, Run.started_at >= since, run_service.operational_only()))
        .group_by(Agent.id, ModelConfig.name)
        .order_by(_agent_order(sort_exprs[sort], order, nulls_last=sort in ("success_rate", "last_run_at")), Agent.id)
    )
    if agent_id:
        query = query.filter(Agent.id == agent_id)
    if mine:
        if user is None:
            raise ValueError("mine 排序需要当前用户")
        query = query.filter(Agent.created_by == user.id)
    if limit is not None:
        query = query.limit(limit)
    conv_q = db.query(Conversation.agent_id, func.count(Conversation.id)).filter(Conversation.created_at >= since)
    msg_q = (
        db.query(Conversation.agent_id, func.count(Message.id))
        .select_from(Message).join(Conversation, Conversation.id == Message.conversation_id)
        .filter(Message.created_at >= since)
    )
    if agent_id:
        conv_q = conv_q.filter(Conversation.agent_id == agent_id)
        msg_q = msg_q.filter(Conversation.agent_id == agent_id)
    # Row 只是"像 tuple"，并不是 tuple，dict(rows) 过不了类型检查，统一走 rows_to_dict。
    conversations = rows_to_dict(conv_q.group_by(Conversation.agent_id).all())
    messages = rows_to_dict(msg_q.group_by(Conversation.agent_id).all())
    items = []
    for row in query.all():
        items.append({
            "agent_id": row.id, "name": row.name, "status": row.status, "model_id": row.model_id, "model_name": row.model_name,
            "conversations": int(conversations.get(row.id, 0)), "messages": int(messages.get(row.id, 0)),
            "last_run_at": row.last_run_at.isoformat() if row.last_run_at else None, **_row_to_metrics(row),
        })
    return {"days": days, "items": items}


def agent_engagement(db: Session, agent_id: int, days: int = 30) -> dict:
    """智能体运营分析（docs/15 OP-07）：活跃 / 新增用户、会话轮数、满意度、首字耗时、用量与来源拆分。

    全部在数据库侧聚合，每个指标一条查询。使用者按 (user_id, channel, api_key_id, end_user, share_id)
    组合去重：API Key 背后的不同终端用户、分享页的不同访客分别算一个使用者。
    """
    if db.get(Agent, agent_id) is None:
        raise BizError(404, "智能体不存在")
    days = _clamp_days(days)
    since, _ = _window(days)
    of_agent = Conversation.agent_id == agent_id
    # 使用者身份键统一 label：两条子查询要按同名列关联，靠自动列名（coalesce_1…）太脆
    user_keys = [
        Conversation.user_id.label("uid"),
        Conversation.channel.label("channel"),
        func.coalesce(Conversation.api_key_id, 0).label("api_key_id"),
        func.coalesce(Conversation.end_user, "").label("end_user"),
        func.coalesce(Conversation.share_id, 0).label("share_id"),
    ]
    # 活跃会话 = 窗口内有新消息的会话（EXISTS 相关子查询，不把会话 id 拉回应用层）
    has_new_message = db.query(Message.id).filter(Message.conversation_id == Conversation.id, Message.created_at >= since).exists()
    active_users_sub = db.query(*user_keys).filter(of_agent, has_new_message).distinct().subquery()
    active_users = int(db.query(func.count()).select_from(active_users_sub).scalar() or 0)
    # 新增用户 = 在该智能体上的第一条会话创建于窗口内，且本人属于活跃用户
    first_seen = db.query(*user_keys, func.min(Conversation.created_at).label("first_at")).filter(of_agent).group_by(*user_keys).subquery()
    new_users = int(
        db.query(func.count()).select_from(first_seen)
        .join(active_users_sub, and_(*[first_seen.c[name] == active_users_sub.c[name] for name in ("uid", "channel", "api_key_id", "end_user", "share_id")]))
        .filter(first_seen.c.first_at >= since).scalar() or 0
    )
    conversations = int(db.query(func.count(Conversation.id)).filter(of_agent, Conversation.created_at >= since).scalar() or 0)
    # 平均轮数：窗口内新建会话的平均用户消息条数；没有用户消息的会话按 0 计入，没有会话时为 null
    turns = (
        db.query(Conversation.id, func.count(Message.id).label("n"))
        .outerjoin(Message, and_(Message.conversation_id == Conversation.id, Message.role == "user"))
        .filter(of_agent, Conversation.created_at >= since)
        .group_by(Conversation.id).subquery()
    )
    avg_turns_raw = db.query(func.avg(turns.c.n)).scalar()
    avg_turns = round(float(avg_turns_raw), 1) if avg_turns_raw is not None else None
    # 满意度：只统计该智能体助手消息上的反馈，窗口按反馈时间切
    ratings = rows_to_dict(
        db.query(MessageFeedback.rating, func.count(MessageFeedback.id))
        .select_from(MessageFeedback)
        .join(Message, Message.id == MessageFeedback.message_id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .filter(of_agent, Message.role == "assistant", MessageFeedback.created_at >= since)
        .group_by(MessageFeedback.rating).all()
    )
    likes, dislikes = int(ratings.get("like", 0)), int(ratings.get("dislike", 0))
    rated = likes + dislikes
    satisfaction = round(likes / rated, 4) if rated else None
    # 首字耗时：只看有值的对话运行（成功收尾才写），P95 用 percentile_cont
    ft_avg, ft_p95 = (
        db.query(func.avg(Run.first_token_ms), func.percentile_cont(0.95).within_group(Run.first_token_ms))
        .select_from(Run)
        .filter(Run.agent_id == agent_id, Run.run_type == "chat", Run.started_at >= since,
                Run.first_token_ms.isnot(None), run_service.operational_only())
        .one()
    )
    usage = _row_to_metrics(_runs_query(db, since, agent_id=agent_id).add_columns(*_metric_columns()).one())
    channel_rows = (
        _runs_query(db, since, agent_id=agent_id)
        .with_entities(Run.source, func.count(Run.id), _status_count("success"))
        .group_by(Run.source).order_by(func.count(Run.id).desc(), Run.source).all()
    )
    return {
        "agent_id": agent_id, "days": days, "timezone": settings.REPORT_TIMEZONE,
        "active_users": active_users, "new_users": new_users,
        "conversations": conversations, "avg_turns": avg_turns,
        "satisfaction": satisfaction, "likes": likes, "dislikes": dislikes,
        "avg_first_token_ms": int(round(float(ft_avg))) if ft_avg is not None else None,
        "p95_first_token_ms": int(round(float(ft_p95))) if ft_p95 is not None else None,
        "prompt_tokens": usage["prompt_tokens"], "completion_tokens": usage["completion_tokens"],
        "total_tokens": usage["total_tokens"], "total_cost": usage["cost"],
        "by_channel": [{"source": row[0], "total": int(row[1] or 0), "success": int(row[2] or 0)} for row in channel_rows],
    }


def workflow_usage(db: Session, days: int = 30, workflow_id: int | None = None) -> dict:
    """按工作流聚合：运行指标（含待审核数）与最近运行时间。"""
    days = _clamp_days(days)
    since, _ = _window(days)
    query = (
        db.query(Workflow.id, Workflow.name, Workflow.status, func.max(Run.started_at).label("last_run_at"), *_metric_columns())
        .select_from(Workflow)
        .outerjoin(Run, and_(Run.workflow_id == Workflow.id, Run.started_at >= since, run_service.operational_only()))
        .group_by(Workflow.id)
        .order_by(func.count(Run.id).desc(), Workflow.id)
    )
    if workflow_id:
        query = query.filter(Workflow.id == workflow_id)
    items = [{
        "workflow_id": row.id, "name": row.name, "status": row.status,
        "last_run_at": row.last_run_at.isoformat() if row.last_run_at else None, **_row_to_metrics(row),
    } for row in query.all()]
    return {"days": days, "items": items}


def _resource_counts(db: Session) -> dict[str, int]:
    """工作台的 12 个资源计数，**一条 SQL 拿完**。

    原来是 12 条独立 count 查询 —— 每次刷新工作台就多 12 次往返（加上下面 pending 的 8 条、
    两次 period_summary、一次 get_system_status，一次概览接近 20 次往返）。

    合成一条 `count(*) filter (where ...)`：PostgreSQL 的 FILTER 子句让一次全表/索引扫描
    同时算出多个条件下的计数。各表都很小（除 runs / documents），单条聚合的成本与逐条相差无几，
    省的是往返与规划开销。

    注意：不同表无法在一条 SELECT 里 count，所以这里是"每张表一条、合并成一次 execute"，
    用 UNION ALL 拼成一个结果集。
    """
    from sqlalchemy import text

    sql = text("""
        select 'agents' as k, count(*) as n from agents
        union all select 'published_agents', count(*) from agents where status = 'published'
        union all select 'models', count(*) from models
        union all select 'enabled_models', count(*) from models where is_enabled
        union all select 'workflows', count(*) from workflows
        union all select 'knowledge_bases', count(*) from knowledge_bases
        union all select 'documents', count(*) from documents
        union all select 'tools', count(*) from tools
        union all select 'prompt_templates', count(*) from prompt_templates
        union all select 'users', count(*) from users where is_active
        union all select 'api_keys', count(*) from api_keys where is_enabled
        union all select 'schedules', count(*) from scheduled_jobs where is_enabled
    """)
    try:
        return {str(k): int(n or 0) for k, n in db.execute(sql).all()}
    except Exception:
        # 兜底：万一表名/列名漂移（迁移没跑完），退回逐条查，至少工作台还能打开。
        # 这里不吞异常原因，记 WARN 便于发现"聚合 SQL 与模型不同步"。
        logger.warning("资源计数聚合查询失败，退回逐条统计", exc_info=True)
        return {
            "agents": db.query(func.count(Agent.id)).scalar() or 0,
            "published_agents": db.query(func.count(Agent.id)).filter(Agent.status == "published").scalar() or 0,
            "models": db.query(func.count(ModelConfig.id)).scalar() or 0,
            "enabled_models": db.query(func.count(ModelConfig.id)).filter(ModelConfig.is_enabled.is_(True)).scalar() or 0,
            "workflows": db.query(func.count(Workflow.id)).scalar() or 0,
            "knowledge_bases": db.query(func.count(KnowledgeBase.id)).scalar() or 0,
            "documents": db.query(func.count(Document.id)).scalar() or 0,
            "tools": db.query(func.count(Tool.id)).scalar() or 0,
            "prompt_templates": db.query(func.count(PromptTemplate.id)).scalar() or 0,
            "users": db.query(func.count(User.id)).filter(User.is_active.is_(True)).scalar() or 0,
            "api_keys": db.query(func.count(ApiKey.id)).filter(ApiKey.is_enabled.is_(True)).scalar() or 0,
            "schedules": db.query(func.count(ScheduledJob.id)).filter(ScheduledJob.is_enabled.is_(True)).scalar() or 0,
        }


def overview(db: Session, viewer: Viewer) -> dict:
    """工作台概览：资源计数、今日 / 7 日运行指标、待处理项、降级项、最近运行。一个接口聚齐，前端不必发十几个请求。"""
    resources = _resource_counts(db)
    status = system_service.get_system_status(db)
    scheduler = status.get("scheduler") or {}
    today_since, _ = _window(1)
    pending = {
        # 编辑器试运行停在审核节点只有发起人自己能批，不算大家的待办
        "awaiting_review": db.query(func.count(Run.id)).filter(Run.status == "awaiting_review", run_service.operational_only()).scalar(),
        "running": db.query(func.count(Run.id)).filter(Run.status == "running").scalar(),
        # 超过 STUCK_RUN_MINUTES 仍 running 的记录通常是进程被杀后没收尾的幽灵记录。
        # 判定线走 run_service.stuck_cutoff：工作台的这个数字与运行记录页"卡住的运行"筛选、
        # 以及处置入口的前置条件必须是同一口径，否则会出现"工作台说有卡住的、点处置却说过期不够"。
        "stuck_running": db.query(func.count(Run.id)).filter(run_service.stuck_condition(run_service.stuck_cutoff())).scalar(),
        "failed_today": db.query(func.count(Run.id)).filter(Run.status == "failed", Run.started_at >= today_since, run_service.operational_only()).scalar(),
        "failed_documents": db.query(func.count(Document.id)).filter(Document.status == "failed").scalar(),
        "processing_documents": db.query(func.count(Document.id)).filter(Document.status.in_(("uploading", "parsing", "chunking"))).scalar(),
        "open_breakers": sum(1 for b in status.get("model_breakers", []) if b.get("state") == "open"),
        "unregistered_schedules": max(0, int(scheduler.get("enabled_jobs", 0)) - int(scheduler.get("registered_jobs", 0))),
    }
    return {
        "resources": {k: int(v or 0) for k, v in resources.items()},
        "today": period_summary(db, 1),
        "last_7d": period_summary(db, 7),
        "pending": {k: int(v or 0) for k, v in pending.items()},
        "degraded": status.get("degraded", []),
        "scheduler": scheduler,
        "recent_runs": run_service.recent_runs(db, viewer, 8),
    }
