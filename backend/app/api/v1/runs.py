"""运行记录（Run）路由：查询对话 / 工作流执行产生的运行记录与汇总。

本模块仅允许 admin / developer 角色访问。
"""

from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.core.batch import BatchIn, run_batch
from app.core.deps import require_roles
from app.core.pagination import PageParams, SortParams, page_params, sort_params, time_range
from app.db.models import User
from app.db.session import get_db
from app.services import run_service, workflow_debug, workflow_service
from app.services.dialog_access import viewer_of

router = APIRouter(prefix="/runs", tags=["runs"])
_time_range = time_range

# 运行状态枚举：running 运行中 / success 成功 / failed 失败 / cancelled 取消 / awaiting_review 等待人工审核
RunStatus = Literal["running", "success", "failed", "cancelled", "awaiting_review"]
# 触发来源（runs.source 列）：与 run_service.RUN_SOURCES 一致；debug 是装配页调试
RunSource = Literal["chat", "ui", "api_key", "schedule", "debug", "share"]


class RunBatchIn(BatchIn[Literal["mark_failed", "cancel"]]):
    """批量处置运行：mark_failed 标记卡住的为失败，cancel 取消运行中的；其余值 422（docs/15 OP-10）。"""


@router.get("")
def list_runs(
    params: PageParams = Depends(page_params),
    sort: SortParams = Depends(sort_params),
    run_type: Literal["chat", "workflow"] | None = Query(None),
    status: RunStatus | None = Query(None),
    agent_id: int | None = Query(None),
    workflow_id: int | None = Query(None),
    user_id: int | None = Query(None),
    model_id: int | None = Query(None),
    source: RunSource | None = Query(None, description="触发来源"),
    schedule_id: int | None = Query(None, description="只返回该定时任务触发的运行"),
    api_key_id: int | None = Query(None, description="只返回该 API Key 发起的运行"),
    q: str | None = Query(None, max_length=200, description="关键词，匹配输入 / 输出 / 错误；必须带 ≤90 天的时间区间"),
    stuck: bool | None = Query(None, description="为 true 时只返回超过阈值仍运行中的（卡住的）运行"),
    started_from: datetime | None = Query(None, description="发起时间下界（含），ISO 8601 带时区"),
    started_to: datetime | None = Query(None, description="发起时间上界（不含），ISO 8601 带时区"),
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("admin", "developer")),
):
    """运行记录列表（分页），可按类型、状态、智能体、工作流、用户、模型、触发来源、定时任务、API Key、是否卡住、发起时间区间过滤，
    关键词 q 匹配输入 / 输出 / 错误（必须带 ≤90 天区间）；sort 可选 id / started_at / finished_at / latency_ms / cost。"""
    started_from, started_to = _time_range(started_from, started_to)
    return run_service.list_runs(db, params, run_type, status, agent_id, workflow_id, user_id, model_id, source,
                                 started_from, started_to, sort, stuck, schedule_id=schedule_id,
                                 api_key_id=api_key_id, q=q, viewer=viewer_of(user))


# 固定路径必须声明在 /{run_id} 之前，否则 "summary" 会被当成 run_id 解析失败
@router.get("/summary")
def summarize_runs(
    run_type: Literal["chat", "workflow"] | None = Query(None),
    agent_id: int | None = Query(None),
    workflow_id: int | None = Query(None),
    user_id: int | None = Query(None),
    model_id: int | None = Query(None),
    source: RunSource | None = Query(None),
    api_key_id: int | None = Query(None, description="只统计该 API Key 发起的运行"),
    q: str | None = Query(None, max_length=200, description="关键词，匹配输入 / 输出 / 错误；必须带 ≤90 天的时间区间"),
    started_from: datetime | None = Query(None),
    started_to: datetime | None = Query(None),
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("admin", "developer")),
):
    """运行记录汇总统计（按状态计数、token、成本、平均 / P50 / P95 耗时、成功率、耗时分布），过滤条件与列表相同以便联动。"""
    started_from, started_to = _time_range(started_from, started_to)
    return run_service.summarize_runs(db, run_type, agent_id, workflow_id, user_id, model_id, source, started_from, started_to,
                                      api_key_id=api_key_id, q=q, viewer=viewer_of(user))


# 批量处置同样是固定路径，必须声明在 /{run_id} 之前（否则 "batch" 会被当成 run_id 解析失败）
@router.post("/batch")
def batch_fail_runs(data: RunBatchIn, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """批量标记失败 / 取消：逐条独立执行并返回成功与失败清单（docs/15 OP-10）。
    某一条不满足前置条件（未超阈值、已终态）只进 failed 清单，不影响其余条目。"""
    return run_batch(db, data.unique_ids(), lambda run_id: run_service.apply_batch_action(db, run_id, data.action, user))


@router.get("/export")
def export_runs(
    sort: SortParams = Depends(sort_params),
    run_type: Literal["chat", "workflow"] | None = Query(None),
    status: RunStatus | None = Query(None),
    agent_id: int | None = Query(None),
    workflow_id: int | None = Query(None),
    user_id: int | None = Query(None),
    model_id: int | None = Query(None),
    source: RunSource | None = Query(None),
    schedule_id: int | None = Query(None),
    stuck: bool | None = Query(None),
    api_key_id: int | None = Query(None, description="只返回该 API Key 发起的运行"),
    q: str | None = Query(None, max_length=200, description="关键词，匹配输入 / 输出 / 错误；必须带 ≤90 天的时间区间"),
    started_from: datetime | None = Query(None, description="发起时间下界（含），ISO 8601 带时区"),
    started_to: datetime | None = Query(None, description="发起时间上界（不含），ISO 8601 带时区"),
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("admin", "developer")),
):
    """按与列表相同的筛选导出 CSV（docs/15 OP-09b）：不分页，超过上限 400；导出本身写审计。

    返回 UTF-8 带 BOM 的流式 CSV（Excel 直接打开不乱码），列含关联名称与 API Key 前缀。
    生成器自己开数据库会话，见 run_service._export_stream。
    """
    started_from, started_to = _time_range(started_from, started_to)
    stream = run_service.export_runs_csv(
        db, user, run_type=run_type, status=status, agent_id=agent_id, workflow_id=workflow_id,
        user_id=user_id, model_id=model_id, source=source, started_from=started_from, started_to=started_to,
        stuck=stuck, schedule_id=schedule_id, api_key_id=api_key_id, q=q, sort=sort,
    )
    filename = f"runs-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}.csv"
    return StreamingResponse(stream, media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/{run_id}")
def get_run(run_id: int, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """按 ID 查询单条运行记录详情（含关联名称与节点日志的输入输出、耗时）。
    developer 打开别人智能体的对话运行时输入输出为空、content_hidden 为真（docs/15 D-14）。"""
    return run_service.get_run(db, run_id, viewer_of(user))


@router.get("/{run_id}/graph")
def get_run_graph(run_id: int, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """这次工作流运行执行的那张图（docs/15 WF-09 流程回放）：试运行是当时的草稿，正式运行是当时的线上版本。
    单独一个接口而不是放进运行详情：图里有提示词与代码，运行详情还开放给 API Key 查自己发起的运行。"""
    return workflow_debug.run_graph(db, run_id)


@router.post("/{run_id}/mark-failed")
def mark_run_failed(run_id: int, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """把一条卡住的运行标记为失败并回收其工作流检查点（docs/15 OP-10）。

    只允许处置超过 STUCK_RUN_MINUTES 仍 running 的运行：未超阈值 400、已终态 409、不存在 404。
    **本接口只改数据库状态，不会中断仍在执行的线程** —— 页面按钮文案必须写清这一点。
    """
    return run_service.fail_stuck_run(db, run_id, user)


@router.post("/{run_id}/cancel")
def cancel_run(run_id: int, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """取消一条运行中的运行，对话与工作流都可以（docs/15 OP-10）。返回 {run_id, status}。

    对话在下一段内容到来时停下、已生成的部分保留；工作流在下一个节点开始前停下。**正在进行的外部调用不会被强行中断**。
    重复取消已取消的 200 且状态不变；已结束或在等待审核的 409；不存在 404。
    """
    return run_service.cancel_run(db, run_id, user)


@router.post("/{run_id}/rerun", status_code=202)
async def rerun_run(run_id: int, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """用这条工作流运行的入参再跑一次（docs/15 OP-10）：建一条新运行后台执行，返回 202 {run_id, status}。

    跑当前线上版本；对话运行 400、还没结束 409、没有记录入参 400、工作流未发布 403、执行槽位已满 429。
    """
    return (await workflow_service.rerun_workflow_run(db, run_id, user)).payload
