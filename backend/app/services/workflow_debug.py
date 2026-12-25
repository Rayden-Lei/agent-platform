"""工作流编辑器的调试（docs/15 WF-07，FR-079）：试运行草稿、在编辑器里审批、单独运行一个节点，以及取某次运行当时的图。

与 workflow_service 的分工：那里是正式运行，读线上发布的快照；这里读**请求带来的草稿**。执行与收尾共用同一套
（workflow_service.submit_run），所以节点日志、取消、用量与成本的口径完全一致。
"""
import asyncio
from datetime import datetime, timedelta, timezone

from langgraph.types import Command
from sqlalchemy.orm import Session

from app.config import settings
from app.core.exceptions import BizError
from app.db.models import Run, User
from app.runtime.workflow_config import load_version_config
from app.services import run_service, workflow_service
from app.services.workflow_service import AcceptedRun
from app.workflow import runner as workflow_runner
from app.workflow.engine import SINGLE_RUN_TYPES, run_single_node, standalone_node
from app.workflow.io_contract import build_initial_state
from app.workflow.validation import graph_shape_errors, references_of

# 试运行停在人工审核节点后，从发起算过了这么久就不能再续跑：编辑器里的调试是即时的，隔很久再批多半已经不是同一张图了。
# 过期的由每日清理（retention_service）收尾成"已取消"并回收检查点
DEBUG_REVIEW_MINUTES = 30


def debug_review_cutoff(now: datetime | None = None) -> datetime:
    """早于这个时刻发起、仍在等待审核的试运行视为过期。"""
    return (now or datetime.now(timezone.utc)) - timedelta(minutes=DEBUG_REVIEW_MINUTES)


async def test_run_workflow(db: Session, graph: dict, inputs: dict | None, user: User, workflow_id: int | None = None,
                            response_mode: str = "blocking") -> dict | AcceptedRun:
    """编辑器内试运行：用**请求内联的 graph（草稿）**直接执行。图或入参不合法 400，且不建运行记录。

    **这是唯一读草稿的执行路径，刻意如此**：试跑的意义就是"改完图先预览效果再决定发不发布"，
    读线上版本会让预览所见非所得。其余四个入口（execute_workflow / 工作流对话 / 定时任务）一律读线上快照，
    不要为了"统一"把这里改成读快照。

    2026-12-25 起写运行记录（D-05）：source=debug，运营指标不计，用量与成本照记。编辑器据此逐节点显示状态与输入输出、
    随时取消、在审核节点上直接审批。图存进 input.graph：审批续跑要接着同一张图跑，而使用者等审批的时候可能已经把画布改掉了。
    入参按开始节点声明校验（io_contract），与正式运行同一套规则——测试通过就意味着正式运行也能跑通。
    workflow_id 只用来把记录挂到所属工作流上，新建还没保存的图没有。
    """
    workflow_service.check_graph(graph)
    workflow_service.reject_incomplete(db, graph)
    initial = build_initial_state(graph, inputs)
    if workflow_id is not None:
        workflow_service.get_workflow(db, workflow_id)
    slot = workflow_runner.acquire()
    try:
        run = run_service.create_run(db, "workflow", user.id, workflow_id=workflow_id, source="debug",
                                     input_data={"inputs": initial["vars"], "graph": graph})
    except BaseException:
        workflow_runner.release(slot)
        raise
    return await workflow_service.submit_run(slot, run.id, lambda _: graph, initial, user.role, response_mode)


async def resume_test_run(db: Session, run_id: int, decision: dict, user: User) -> dict | AcceptedRun:
    """试运行停在人工审核节点时，发起人在编辑器里审批，后台接着跑，立即返回。

    只有发起人能批（别人的、不是试运行的一律 404），过期的不能再续跑（409）。
    先用带前置条件的 UPDATE 把状态从 awaiting_review 改成 running，连点两次只有一次生效。
    """
    run = db.get(Run, run_id)
    if run is None or run.source != "debug" or run.run_type != "workflow" or run.user_id != user.id:
        raise BizError(404, "试运行不存在")
    if run.status != "awaiting_review":
        raise BizError(409, "这次试运行不在等待审核")
    if run.started_at is None or run.started_at < debug_review_cutoff():
        raise BizError(409, f"试运行等待审核超过 {DEBUG_REVIEW_MINUTES} 分钟，请重新运行")
    graph = (run.input or {}).get("graph") or {}
    slot = workflow_runner.acquire()
    try:
        claimed = db.query(Run).filter(Run.id == run_id, Run.status == "awaiting_review").update(
            {Run.status: "running"}, synchronize_session=False)
        db.commit()
        if not claimed:
            raise BizError(409, "这次试运行不在等待审核")
    except BaseException:
        workflow_runner.release(slot)
        raise
    return await workflow_service.submit_run(slot, run_id, lambda _: graph, Command(resume=decision), user.role, "async")


async def test_node(db: Session, node: dict, value: object, user: User) -> dict:
    """单独运行一个节点：给定输入跑一次，返回输出、耗时与用量。不建运行记录，模型调用照常进调用日志。

    节点里的变量引用要由调用方先换成具体值：离开整张图，引用没有来源可取，照跑只会得到空值。
    失败处理里的"失败后怎么办"不生效（standalone_node 去掉）：单独运行就是要看它本身成不成功。
    """
    errors = graph_shape_errors({"nodes": [node]})
    if not errors and node.get("type") not in SINGLE_RUN_TYPES:
        raise BizError(400, "这类节点不能单独运行，请运行整个流程")
    if not errors:
        node = standalone_node(node)
        refs = references_of(node)
        if refs:
            raise BizError(400, "单独运行前要给变量填上具体的值：" + "、".join(refs))
        # 只看这个节点自己的问题：没有开始 / 结束、没有连线都是"单独运行"的应有之义
        errors = [i["message"] for i in workflow_service.check_graph_issues(db, {"nodes": [node], "edges": []})
                  if i["code"] in ("structure", "missing_required", "missing_reference")]
    if errors:
        raise BizError(400, "节点配置有误：" + "；".join(errors))
    future = workflow_runner.submit(workflow_runner.acquire(), run_single_node, node, value, user.role)
    task = asyncio.wrap_future(future)
    done, _ = await asyncio.wait({task}, timeout=settings.WORKFLOW_BLOCKING_TIMEOUT_S)
    if not done:
        task.add_done_callback(workflow_service.log_abandoned_result)
        raise BizError(504, f"节点运行超过 {settings.WORKFLOW_BLOCKING_TIMEOUT_S} 秒还没结束")
    return task.result()


def run_graph(db: Session, run_id: int) -> dict:
    """这次运行执行的那张图（流程回放用）：试运行取当时的草稿，正式运行取当时的线上版本。"""
    run = db.get(Run, run_id)
    if run is None:
        raise BizError(404, "运行记录不存在")
    if run.source == "debug" and run.run_type == "workflow":
        return (run.input or {}).get("graph") or {}
    if run.workflow_id is None or run.workflow_version is None:
        raise BizError(404, "这条运行没有对应的流程图")
    return load_version_config(db, run.workflow_id, run.workflow_version).graph
