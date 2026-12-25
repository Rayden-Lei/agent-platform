"""运营统计路由：工作台概览、按天趋势、按模型 / 智能体 / 工作流 / 工具聚合。

全部只读，admin / developer 可访问；数据在数据库侧聚合，时间窗按 REPORT_TIMEZONE 切天。
"""

from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.config import settings
from app.core.deps import require_roles
from app.db.models import User
from app.db.session import get_db
from app.services import stats_service, tool_call_service
from app.services.dialog_access import viewer_of

router = APIRouter(prefix="/stats", tags=["stats"])


def _days(days: int = Query(30, ge=1, description="最近多少天（含今天），超过上限按上限截断")) -> int:
    return min(days, settings.STATS_MAX_DAYS)


@router.get("/overview")
def overview(db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """工作台概览：资源计数、今日与 7 日运行指标、待处理项、降级项、最近运行。"""
    return stats_service.overview(db, viewer_of(user))


@router.get("/runs/daily")
def runs_daily(
    days: int = Depends(_days),
    run_type: Literal["chat", "workflow"] | None = Query(None),
    agent_id: int | None = Query(None),
    workflow_id: int | None = Query(None),
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("admin", "developer")),
):
    """按天的运行数（分状态）、token、成本、平均耗时；缺失日期补零。"""
    return stats_service.daily_runs(db, days, run_type, agent_id, workflow_id)


@router.get("/runs/summary")
def runs_period_summary(
    days: int = Depends(_days),
    run_type: Literal["chat", "workflow"] | None = Query(None),
    agent_id: int | None = Query(None),
    workflow_id: int | None = Query(None),
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("admin", "developer")),
):
    """时间窗内的汇总指标（成功率、平均耗时、token、成本）。"""
    return {"days": days, **stats_service.period_summary(db, days, run_type, agent_id, workflow_id)}


@router.get("/api-keys/{key_id}")
def api_key_usage(key_id: int, days: int = Depends(_days), db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """按 Key 的用量：时间窗汇总 + 按天趋势（docs/15 PB-13）。developer 只能看本人创建的 Key，他人的 404。"""
    return stats_service.api_key_usage(db, key_id, days, user)


@router.get("/models")
def models_usage(days: int = Depends(_days), model_id: int | None = Query(None), db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """按模型聚合的用量、成本、成功率、引用智能体数与熔断状态。"""
    return stats_service.model_usage(db, days, model_id)


@router.get("/agents")
def agents_usage(
    days: int = Depends(_days),
    agent_id: int | None = Query(None),
    sort: Literal["runs", "success_rate", "total_tokens", "total_cost", "conversations", "last_run_at"] = Query("runs"),
    order: Literal["asc", "desc"] = Query("desc"),
    limit: int | None = Query(None, ge=1, le=100, description="只取前 N 个；不传时保持原有行为（不限量）"),
    mine: bool = Query(False, description="true 时只统计当前用户创建的智能体"),
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("admin", "developer")),
):
    """按智能体聚合的运行指标、会话数与消息数；支持白名单排序、限量与只看我创建的（docs/15 OP-19）。"""
    return stats_service.agent_usage(db, days, agent_id, sort=sort, order=order, limit=limit, mine=mine, user=user)


@router.get("/agents/{agent_id}/engagement")
def agent_engagement(agent_id: int, days: int = Depends(_days), db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """智能体运营分析（docs/15 OP-07）：活跃 / 新增用户、会话轮数、满意度、首字耗时与来源拆分。"""
    return stats_service.agent_engagement(db, agent_id, days)


@router.get("/workflows")
def workflows_usage(days: int = Depends(_days), workflow_id: int | None = Query(None), db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """按工作流聚合的运行指标与最近运行时间。"""
    return stats_service.workflow_usage(db, days, workflow_id)


@router.get("/tools")
def tools_usage(days: int = Depends(_days), tool_id: int | None = Query(None), db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """按工具聚合的调用数、失败与拒绝、成功率、平均与 P95 耗时、最近一次调用（docs/15 RS-09）；工具页测试与调试不计入。"""
    return tool_call_service.tool_usage(db, days, tool_id)
