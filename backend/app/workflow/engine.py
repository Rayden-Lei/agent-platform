import asyncio
import json
import logging
import operator
import time
import warnings
from collections import defaultdict
from collections.abc import Hashable
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Annotated, Any, Callable, TypedDict

import httpx
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.errors import GraphInterrupt, GraphRecursionError
from langgraph.graph import END, START, StateGraph
from langgraph.prebuilt import create_react_agent
from langgraph.types import interrupt

from app.config import settings
from app.core.exceptions import BizError
from app.db.models import ModelConfig, RunNode, Tool
from app.db.session import SessionLocal
from app.model_gateway import breaker
from app.model_gateway.gateway import ModelCall, build_llm, guarded_invoke, log_switch, usage_of
from app.rag.retriever import retrieve
from app.runtime import sandbox
from app.runtime.agent_config import resolve_live_config, usable_model
from app.runtime.fallback import fallback_call_of, record_model_switch
from app.runtime.retrieval import kb_context_block, retrieve_all
from app.runtime.skills import enabled_skills, skills_block
from app.tools.executor import execute_tool
from app.tools.langchain_tools import build_tools
from app.tools.permission import ToolCallContext
from app.tools.schema import check_tool_args
from app.core import outbound
from app.workflow import cancel, classifier, error_policy
from app.workflow.checkpointer import new_saver
from app.workflow.io_contract import end_outputs
from app.workflow.safe_eval import ConditionSyntaxError, evaluate
from app.workflow.validation import (
    BRANCH_VALUES, branch_predecessors, edge_branch, join_predecessors, node_label, node_title, validate_graph,
)

# 工具循环与对话执行器（services/chat_runner）用同一个 create_react_agent；它在 LangGraph 1.x 标了弃用，
# 迁到 langchain.agents.create_agent 要两处一起改，届时再去掉这条（与 chat_runner 同一条过滤）
warnings.filterwarnings("ignore", message=".*create_react_agent.*")
logger = logging.getLogger(__name__)


def _merge_dict(current: dict, update: dict) -> dict:
    return {**(current or {}), **(update or {})}


def _last_write(current: Any, update: Any) -> Any:
    return update


def _merge_usage(current: dict | None, update: dict | None) -> dict:
    """按模型累加 token 用量：{模型 id: {prompt_tokens, completion_tokens, total_tokens}}。

    为什么用 reducer 而不是覆盖：并行分支里两个智能体节点可能在同一超步各自写一次，
    没有 reducer 会抛 InvalidUpdateError；覆盖则会丢掉其中一个分支的用量，成本算少。
    键用字符串（模型 id），因为 state 会被 JSON 序列化进检查点，JSON 的对象键只能是字符串。
    """
    merged = {k: dict(v or {}) for k, v in (current or {}).items()}
    for mid, usage in (update or {}).items():
        key = str(mid)
        slot = merged.setdefault(key, {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0})
        for field in ("prompt_tokens", "completion_tokens", "total_tokens"):
            slot[field] = int(slot.get(field) or 0) + int((usage or {}).get(field) or 0)
    return merged


class WorkflowState(TypedDict, total=False):
    """图状态。节点只返回增量，由 reducer 合并：steps 追加、node_outputs 合并、output 取最后一次写入。

    没有 reducer 的键在同一超步被两个节点写入会抛 InvalidUpdateError，并行分支（FR-029）靠这三个 reducer 才能跑；
    串行图下合并结果与"整体覆盖"完全相同。其余键只有单个写者，保持普通覆盖。
    """

    input: Any
    vars: dict
    output: Annotated[Any, _last_write]
    condition_result: bool
    # 最近一次执行的循环节点的第几次经过：只给条件表达式里的 loop_index 用（单循环的图里与改造前一致）
    loop_index: int
    # 每个循环节点各自的计数与本次判定（2026-12-06 前所有循环共用 loop_index：第二个循环接着第一个的计数，
    # 循环体一次都不执行）。退出时计数归零，外层循环再次进入时从头数
    loop_counts: Annotated[dict, _merge_dict]
    loop_decisions: Annotated[dict, _merge_dict]
    review_result: str
    # 每个审核节点的结论（approved / rejected），有驳回分支的审核节点按它路由
    review_decisions: Annotated[dict, _merge_dict]
    node_outputs: Annotated[dict, _merge_dict]
    # 节点这一次该走哪个分支：on_error=branch 的动作节点写 ok / error，问题分类节点写类别编号；循环里多次执行以最近一次为准
    node_routes: Annotated[dict, _merge_dict]
    steps: Annotated[list, operator.add]
    # 每个智能体节点按模型累计的 token 用量，收尾时据此折算成本（runs.token_usage / runs.cost）。
    # 2026-11-18 前工作流运行从不写这两列，运营统计里工作流的 token 与成本恒为 0。
    usage_by_model: Annotated[dict, _merge_usage]


# checkpointer 用 Postgres（docs/15 WF-12、docs/09 第二梯队）。2026-11-15 前这里是模块级 MemorySaver()：
# 每个 thread 的完整 state 快照永久留在进程内存里（steps 还在追加，并行/循环更大），
# 且进程重启后 awaiting_review 的运行再也续不上（docs/02 第 5 节）。
# 现在由 app/workflow/checkpointer 提供进程级连接池，每次编译绑一个新 saver 实例：
# run 与 resume 靠 thread_id（运行记录 id）在库里对上，跨进程/重启都能续；
# 终态清理与连接池生命周期见 checkpointer 模块。


def _eval_condition(expr: str, state: WorkflowState) -> bool:
    """按表达式决定分支。走 safe_eval 的 AST 白名单求值器，不用 eval。

    2026-11-14 前这里是 eval(expr, {"__builtins__": {}}, ns)。那个「受限命名空间」挡不住
    对象图逃逸：().__class__.__base__.__subclasses__() 能拿到任意类，进而起子进程执行命令
    （实测可跑），而同一张图里的 code 节点是有沙箱的 —— 条件节点就成了唯一越狱口。
    白名单求值器只认比较 / 逻辑 / 算术 / 少量内置函数，语法上就拿不到对象引用。

    求值失败（语法错、类型对不上、除以 0）按 false 走：图保存时 validate_graph 已挡下语法错，
    走到这里多半是变量值类型不符合预期，不该让整个运行失败，但必须留日志否则无从排查。
    """
    env = {
        "input": state.get("input"),
        "output": state.get("output"),
        "loop_index": state.get("loop_index"),
        "review_result": state.get("review_result"),
        "vars": state.get("vars") or {},
    }
    try:
        return bool(evaluate(expr, env))
    except ConditionSyntaxError as e:
        logger.warning("条件表达式求值失败，按 false 处理：expr=%r error=%s", expr, e)
        return False


def _require_int(config: dict, key: str) -> int:
    """取节点配置里的必填整数。图保存与运行前已校验（validate_graph），这里再确认一次：
    直接手写 graph_data 的调用（测试）会拿到明确的 400，而不是把 None 传下去在别处炸。"""
    value = config.get(key)
    if isinstance(value, bool) or value is None:
        raise BizError(400, f"节点配置 {key} 必须是整数")
    try:
        return int(value)  # 兼容存量图里把 id 存成字符串的情况
    except (TypeError, ValueError):
        raise BizError(400, f"节点配置 {key} 必须是整数")


def _require_str(config: dict, key: str) -> str:
    """取节点配置里的必填非空字符串，语义同 _require_int。"""
    value = config.get(key)
    if not isinstance(value, str) or not value:
        raise BizError(400, f"节点配置 {key} 必须是非空字符串")
    return value


# 正在执行的节点叫什么：_guarded 在进入节点前写入，_start_node 落节点日志时读。
# 走 contextvars 而不是给十几个节点工厂各加一个参数：名称只有写日志用得到，与 error_policy 的尝试序号同一写法
_node_title_var: ContextVar[str | None] = ContextVar("wf_node_title", default=None)


def _guarded(run_id: int | None, fn: Callable, title: str | None = None) -> Callable:
    """节点执行前查一次取消标记（docs/15 WF-05）：命中直接抛 RunCancelled，不写任何节点日志。

    包装放在**节点函数之外**，而不是塞进 _start_node：节点函数都是
    "rn_id = _start_node(...)" + "except: _node_failed(rn_id, ...)" 的形状，
    若 _start_node 自己抛，rn_id 未赋值，except 分支会拿未定义变量再抛一次，真正的错误信息就丢了。
    在节点函数之前抛，既满足"命中则不再新增节点日志"，也让异常干净地穿出图。
    """
    def run(state: WorkflowState) -> dict:
        cancel.raise_if_cancelled(run_id)
        token = _node_title_var.set(title)
        try:
            return fn(state)
        finally:
            _node_title_var.reset(token)
    return run


def _log_payload(value: Any) -> dict:
    """节点日志里的输入 / 输出：JSON 文本，超过 WORKFLOW_NODE_LOG_MAX_CHARS 时截断并标注原长度（docs/15 WF-09）。

    2026-12-06 前写死截到 500 字且不做任何标记：上游返回一段长 JSON，日志里只剩开头，
    排查时既看不全、也不知道被截过。现在默认保留 2 万字，超出时 truncated / original_length 让页面能如实提示。
    """
    text = json.dumps(value, ensure_ascii=False, default=str)
    limit = max(1, settings.WORKFLOW_NODE_LOG_MAX_CHARS)
    if len(text) <= limit:
        return {"data": text}
    return {"data": text[:limit], "truncated": True, "original_length": len(text)}


def _start_node(run_id: int | None, node_id: str, node_type: str, input_data: Any = None) -> int:
    """节点开始：写入 running 状态日志，返回 RunNode.id。每个节点都必须调用。

    attempt 取包装器写入的当前尝试序号（没配失败处理的节点恒为 1，见 error_policy）；
    同时把本次尝试的日志 id 记进 contextvars，失败收尾时据此把状态改成 exception。
    """
    if not run_id:
        # 试运行不建运行记录：记 0 表示"节点确实开始了，只是没有日志行"，失败后处理照常生效
        error_policy.note_attempt_rn_id(0)
        return 0
    db = SessionLocal()
    try:
        rn = RunNode(
            run_id=run_id, node_id=node_id, node_type=node_type, node_title=_node_title_var.get(), status="running",
            attempt=error_policy.current_attempt(),
            input=_log_payload(input_data),
            started_at=datetime.now(timezone.utc),
        )
        db.add(rn)
        db.commit()
        db.refresh(rn)
        error_policy.note_attempt_rn_id(rn.id)
        return rn.id
    finally:
        db.close()


def _finish_node(rn_id: int, status: str, output: Any = None, error: str | None = None) -> None:
    """节点结束：写入 success/failed 状态与输出。每个节点都必须调用。"""
    if not rn_id:
        return
    db = SessionLocal()
    try:
        rn = db.get(RunNode, rn_id)
        if rn:
            rn.status = status
            if output is not None:
                rn.output = _log_payload(output)
            if error:
                rn.error = str(error)[:1000]
            # awaiting_review 不是结束：resume 后同一节点会另起一条日志，这里只给终态与成功写结束时间
            if status != "awaiting_review":
                rn.finished_at = datetime.now(timezone.utc)
            db.commit()
    finally:
        db.close()


def _node_failed(rn_id: int, run_id: int | None, node_id: str, node_type: str, exc: Exception) -> None:
    """节点失败的统一收尾：写 failed 节点日志 + 带堆栈的错误日志。

    调用后必须 raise，让 workflow_service 把整条运行记录置为 failed；
    只写节点日志不抛异常会得到"节点失败但运行成功"的自相矛盾记录。
    """
    _finish_node(rn_id, "failed", error=str(exc))
    logger.exception("工作流节点执行失败 run_id=%s node_id=%s type=%s", run_id, node_id, node_type)


def _mark_node_exception(rn_id: int, output: Any, error: str) -> None:
    """把最终失败但被 on_error=default / branch 接住的那次尝试改成 exception（运行继续）。

    这次尝试的日志此前已由 _node_failed 写成 failed，这里覆盖成"异常（已处理）"并补上策略给出的输出。
    """
    _finish_node(rn_id, "exception", output=output, error=error)


def _extract_field(value: Any, field: str | None) -> Any:
    """按点路径从输出中提取字段，支持 dict/list/JSON 字符串。field 为空（未配置）时原样返回。"""
    if not field:
        return value
    for p in str(field).split("."):
        if value is None:
            return None
        if isinstance(value, dict):
            value = value.get(p)
        elif isinstance(value, (list, tuple)):
            try:
                value = value[int(p)]
            except (ValueError, IndexError):
                return None
        elif isinstance(value, str):
            try:
                parsed = json.loads(value)
            except json.JSONDecodeError:
                # 上游输出不是 JSON，取不到字段属预期内情况（如取纯文本的 .code），不打日志避免刷屏
                return None
            value = _extract_field(parsed, p)
        else:
            return None
    return value


def _resolve_ref(state: WorkflowState, ref: str) -> Any:
    """解析变量引用，支持 {{input}} / {{output}} / {{node_id}} / {{node_id.field.path}}。"""
    if not ref:
        return None
    ref = str(ref).strip()
    if ref.startswith("{{") and ref.endswith("}}"):
        ref = ref[2:-2].strip()
    if not ref:
        return None
    if ref == "input":
        return state.get("input")
    if ref == "output":
        return state.get("output")
    parts = ref.split(".")
    first = parts[0]
    # start 指向开始节点声明的全部变量（{{start.变量名}}，docs/15 WF-04）；input 是"主输入"，
    # 两者不是同一个值：只有单变量或变量名叫 input 时才重合（见 io_contract.main_input）
    if first == "start":
        value = state.get("vars") or (state.get("node_outputs") or {}).get("start")
    elif first == "input":
        value = state.get("input")
    elif first == "output":
        value = state.get("output")
    else:
        value = (state.get("node_outputs") or {}).get(first)
    return _extract_field(value, ".".join(parts[1:])) if len(parts) > 1 else value


def _get_node_input(state: WorkflowState, config: dict, default_ref: str | None = None) -> Any:
    """按 config.input_ref 解析节点输入；未指定时取 default_ref 指向的节点输出（并行分支内由编译期给出前驱），
    再退到上一节点 output，最后回退 input。"""
    ref = (config or {}).get("input_ref")
    if ref:
        return _resolve_ref(state, ref)
    if default_ref:
        return (state.get("node_outputs") or {}).get(default_ref)
    return state.get("output") if state.get("output") is not None else state.get("input")


def _finalize_node_output(node_id: str, raw_output: Any, config: dict) -> dict:
    """按 config.output_field 提取字段，返回写入 output 与 node_outputs 的增量（由 reducer 合并进 state）。"""
    out = _extract_field(raw_output, (config or {}).get("output_field"))
    return {"output": out, "node_outputs": {node_id: out}}


def _make_agent_node(config: dict, run_id: int | None, node_id: str, role: str | None = None, default_ref: str | None = None) -> Callable:
    """Agent 节点工厂：按 config.agent_id 取智能体的线上版本，装配与对话同一份上下文后调 LLM。

    节点函数签名 (state) -> dict；与对话同一口径（runtime/）：只读线上快照不读草稿，
    智能体不存在 / 未发布 / 已下线、模型不可用都经 _node_failed 记录后抛出，整条运行置为 failed。
    系统提示 = 智能体提示词（可被 config.prompt 覆盖）+ 技能（常驻正文与目录）+ 知识库参考片段
    （零命中时是"未命中"约束）；检索以节点输入为查询、按触发者角色 role 过滤，与知识库检索节点同一口径。
    绑了工具或技能时走与对话相同的工具循环（见 _invoke_with_tools）；什么都没绑时仍是一次模型调用。
    2026-12-06 前只拿系统提示词调模型：同一个智能体在对话里答得出，放进工作流就不带知识库、工具与技能。
    2026-09-25 前读的是草稿行、不查模型停用，智能体不存在时还把错误文案当输出继续往下跑。
    default_ref（所有工厂同义）：并行分支内由编译期给出的前驱节点 id，未配 input_ref 时默认取它的输出。
    """
    agent_id = _require_int(config, "agent_id")
    prompt_override = config.get("prompt")

    def run(state: WorkflowState) -> dict:
        input_val = _get_node_input(state, config, default_ref)
        rn_id = _start_node(run_id, node_id, "agent", input_val)
        db = SessionLocal()
        try:
            live = resolve_live_config(db, agent_id)
            model = usable_model(db, live.model_id)
            question = str(input_val)
            skills = enabled_skills(db, live.skill_ids)
            system_prompt = (prompt_override or live.system_prompt) + skills_block(skills)
            if live.kb_ids:
                # 工作流里没有对话历史可改写，直接以节点输入作查询
                system_prompt += "\n\n" + kb_context_block(retrieve_all(live.kb_ids, [question], role).citations)
            messages = [SystemMessage(content=system_prompt), HumanMessage(content=question)]
            content, usage, answered_by = _answer_with_backup(
                ModelCall(model, build_llm(model, live.params)), fallback_call_of(db, model, live.params), run_id,
                lambda call, first_reply: _call_agent_model(db, live, call, skills, messages, run_id, first_reply))
            out = _finalize_node_output(node_id, content, config)
            out["steps"] = [f"agent:{live.name}"]
            if usage:
                # 记到运行上：工作流的 token 与成本原先一直是 0（2026-11-18 审计）
                out["usage_by_model"] = {str(answered_by.id): usage}
            _finish_node(rn_id, "success", out["output"])
            return out
        except Exception as e:
            _node_failed(rn_id, run_id, node_id, "agent", e)
            raise
        finally:
            db.close()

    return run


class _FirstReply(BaseCallbackHandler):
    """记住模型有没有成功返回过一次。工具循环里第一次返回之后工具可能已经执行，这时再换模型重来会把工具又执行一遍。"""

    def __init__(self) -> None:
        self.seen = False

    def on_llm_end(self, response, **kwargs) -> None:  # noqa: ARG002（签名由 LangChain 定）
        self.seen = True


def _answer_with_backup(primary: ModelCall, backup: ModelCall | None, run_id: int | None,
                        ask: Callable[[ModelCall, _FirstReply], tuple[Any, dict]]) -> tuple[Any, dict, ModelConfig]:
    """节点里的一次模型回答（智能体、问题分类共用），返回 (正文, 用量, 实际回答的模型)。怎么问由 ask 决定。

    备用模型（docs/15 RS-03）与对话同一口径：主模型一次都没答成、且换模型可能有用时切一次，备用也失败就把它的错误抛出去。
    """
    first_reply = _FirstReply()
    try:
        content, usage = ask(primary, first_reply)
        return content, usage, primary.model
    except Exception as e:
        if backup is None or first_reply.seen or not breaker.can_fail_over(e):
            raise
        log_switch(primary.model, backup.model, e, run_id)
    if run_id is not None:  # 编辑器试跑没有运行记录
        record_model_switch(run_id, primary.model.id, backup.model.id)
    content, usage = ask(backup, _FirstReply())
    return content, usage, backup.model


def _call_agent_model(db, live, call: ModelCall, skills: list, messages: list, run_id: int | None, first_reply: _FirstReply) -> tuple[Any, dict]:
    if live.tool_ids or skills:
        return _invoke_with_tools(db, live, call.model, call.llm, skills, messages, run_id, first_reply)
    return _ask_once(call, messages, run_id)


def _ask_once(call: ModelCall, messages: list, run_id: int | None) -> tuple[Any, dict]:
    # 经熔断包装：打开期直接抛 503，节点按失败收尾，错误文本含"熔断中"
    resp = guarded_invoke(call.model, call.llm, messages, purpose="workflow", run_id=run_id)
    return resp.content, usage_of(resp)


def _make_classifier_node(config: dict, run_id: int | None, node_id: str, default_ref: str | None = None) -> Callable:
    """问题分类节点（docs/15 WF-15）：让模型从声明的类别里选一个，选中的编号写进 node_routes 供条件边路由。

    和条件节点一样只管分流，不改"上一个节点的输出"：分完类，下游默认拿到的仍是用户原话。
    要用分类结果就引用 {{节点编号.name}}；reply 是模型原话，排查"为什么分到其他"时看它。
    空输入、模型说都不是、回复认不出来都走「其他」；模型调用失败则节点失败 —— 把故障悄悄算成「其他」，只会让人以为分类不准。
    """
    model_id = _require_int(config, "model_id")
    classes = classifier.classes_of(config)
    instruction = str(config.get("instruction") or "").strip()

    def run(state: WorkflowState) -> dict:
        input_val = _get_node_input(state, config, default_ref)
        rn_id = _start_node(run_id, node_id, "classifier", input_val)
        db = SessionLocal()
        try:
            question = classifier.question_text(input_val)
            out: dict[str, Any] = {}
            matched, reply = None, ""
            if question:
                model = usable_model(db, model_id)
                messages = classifier.build_messages(classes, instruction, question)
                content, usage, answered_by = _answer_with_backup(
                    ModelCall(model, build_llm(model)), fallback_call_of(db, model), run_id,
                    lambda call, _: _ask_once(call, messages, run_id))
                reply = classifier.reply_text(content)
                matched = classifier.match_class(reply, classes)
                if usage:
                    out["usage_by_model"] = {str(answered_by.id): usage}
            route = matched.id if matched else classifier.OTHER
            name = matched.name if matched else classifier.OTHER_NAME
            result = {"id": route, "name": name, "reply": reply[:classifier.REPLY_LOG_MAX]}
            out.update(node_outputs={node_id: result}, node_routes={node_id: route}, steps=[f"classifier:{name}"])
            _finish_node(rn_id, "success", result)
            return out
        except Exception as e:
            _node_failed(rn_id, run_id, node_id, "classifier", e)
            raise
        finally:
            db.close()

    return run


class _ToolLoop:
    """把工具循环包成 guarded_invoke 能调的对象：轮数超限不是模型故障，不能记进熔断。

    guarded_invoke 对 invoke 抛出的任何异常都记一次模型失败，连续几次就熔断这个模型；
    GraphRecursionError 是"模型一直要调工具、停不下来"，在这里转成 None，由调用方按节点失败收尾。
    """

    def __init__(self, graph, recursion_limit: int, first_reply: _FirstReply):
        self.graph = graph
        self.config: RunnableConfig = {"recursion_limit": recursion_limit, "callbacks": [first_reply]}

    def invoke(self, input_value):
        try:
            return self.graph.invoke(input_value, self.config)
        except GraphRecursionError:
            return None


def _invoke_with_tools(db, live, model, llm, skills: list, messages: list, run_id: int | None, first_reply: _FirstReply) -> tuple[Any, dict]:
    """绑了工具或技能的智能体节点：与对话同一个工具循环（create_react_agent），同步跑完取最终回答。

    工具装配与对话同一口径（build_tools：绑定且启用的才暴露，外部工具经执行闸门判白名单，source=workflow 留痕）。
    每轮是"模型 → 工具"两步，recursion_limit = 2 × 最多轮数（智能体的对话设置，没设跟随全局）+ 1，超过即按节点失败收尾。
    返回 (最终回答, 本节点所有模型调用的用量之和)。
    """
    tool_dbs = db.query(Tool).filter(Tool.id.in_(live.tool_ids)).all() if live.tool_ids else []
    tools = build_tools(tool_dbs, source="workflow", agent_id=live.agent_id, run_id=run_id, skills=skills)
    max_rounds = live.max_tool_rounds
    loop = _ToolLoop(create_react_agent(llm, tools), 2 * max_rounds + 1, first_reply)
    result = guarded_invoke(model, loop, {"messages": messages}, purpose="workflow", run_id=run_id)
    if result is None:
        raise ValueError(f"智能体工具调用超过 {max_rounds} 轮上限，已终止")
    replies = [m for m in result["messages"] if isinstance(m, AIMessage)]
    usage: dict = {}
    for reply in replies:
        for key, value in usage_of(reply).items():
            usage[key] = usage.get(key, 0) + value
    return (replies[-1].content if replies else ""), usage


def _resolve_param_value(state: WorkflowState, value: Any) -> Any:
    """固定参数里的一个值：整串是 {{xxx}} 时按引用取值，其余原样（不拼接、不做模板插值）。

    只支持"整串就是一个引用"：部分替换会把数字变成字符串（3 → "3"），
    而工具参数声明是有类型的，静默转字符会掩盖调用错误。
    """
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("{{") and text.endswith("}}") and text.count("{{") == 1:
            return _resolve_ref(state, text)
    return value


def _make_tool_node(config: dict, run_id: int, node_id: str, default_ref: str | None = None) -> Callable:
    """工具节点工厂：按 config.tool_name 查工具；配了固定 args 用固定参数，否则把输入按 JSON 解析为参数。

    工具执行是异步的（execute_tool），而 LangGraph 节点是同步函数，这里用 asyncio.run 桥接；
    当前调用路径是同步 invoke，若未来在已有事件循环里运行本图会报错，需换桥接方式。
    """
    tool_name = config.get("tool_name")
    fixed_args = config.get("args")

    def run(state: WorkflowState) -> dict:
        input_val = _get_node_input(state, config, default_ref)
        rn_id = _start_node(run_id, node_id, "tool", input_val)
        db = SessionLocal()
        try:
            # 取两行：重名时明确失败，而不是 .first() 静默取任意一行（调用点会调错工具且看不出来）。
            # 不存在 / 重名都抛出、整条运行 failed：2026-12-06 前这两种情况只把节点标 failed，
            # 却把错误 JSON 当正常输出继续往下传，下游节点拿着 {"error": ...} 跑完，运行记成 success
            candidates = db.query(Tool).filter(Tool.name == tool_name).limit(2).all()
            if not candidates:
                raise ValueError(f"工具不存在: {tool_name}")
            if len(candidates) > 1:
                raise ValueError(f"工具名称重复，无法确定调用哪一个: {tool_name}")
            tool_db = candidates[0]
            if not tool_db.is_enabled:
                raise ValueError(f"工具已停用: {tool_name}")
            if fixed_args:
                # 固定参数里可以填变量引用（{{start.question}} / {{node_1.data}}）：按声明逐字段配置时，
                # 用户既要能填常量也要能接上游，这里统一在调用前解析
                args = {k: _resolve_param_value(state, v) for k, v in fixed_args.items()}
            else:
                args = json.loads(input_val) if isinstance(input_val, str) else (input_val or {})
            # HTTP 工具按参数声明校验（FR-030）：不合法抛 ValueError → 节点 failed，错误文本"参数校验失败：..."
            args = check_tool_args(tool_db, args)
            # 执行闸门按 workflow 来源判定（docs/16 P3a）：目标地址不在 allowed_hosts 内直接拒绝。
            # 把 denied 转成 ValueError 让节点 failed——工作流没有"把错误回给模型再重试"的回合，
            # 继续跑只会拿一个 error 当正常输出传给下游节点。
            result = asyncio.run(execute_tool(tool_db, args, ToolCallContext(tool=tool_db, source="workflow", run_id=run_id)))
            if result.get("denied"):
                raise ValueError(result.get("error") or "工具调用被拒绝")
            out = _finalize_node_output(node_id, result, config)
            out["steps"] = [f"tool:{tool_name}"]
            _finish_node(rn_id, "success", out["output"])
            return out
        except Exception as e:
            _node_failed(rn_id, run_id, node_id, "tool", e)
            raise
        finally:
            db.close()

    return run


def _make_condition_node(config: dict, run_id: int, node_id: str, default_ref: str | None = None) -> Callable:
    """条件节点工厂：对 config.expression 求值，结果写进 state.condition_result 供条件边路由。

    表达式异常按 false 处理（见 _eval_condition），因此上游字段拼写错误时，
    条件分支会静默走 false 分支，排查时靠 warning 日志定位。
    """
    expr = config.get("expression", "")

    def run(state: WorkflowState) -> dict:
        input_val = _get_node_input(state, config, default_ref)
        rn_id = _start_node(run_id, node_id, "condition", input_val)
        result = _eval_condition(expr, state)
        out = {"condition_result": result, "steps": [f"condition:{bool(result)}"]}
        _finish_node(rn_id, "success", result)
        return out

    return run


def _make_kb_node(config: dict, run_id: int | None, node_id: str, role: str | None = None, default_ref: str | None = None) -> Callable:
    """知识库检索节点工厂：按 config.kb_id/top_k 调用 retrieve，检索结果作为节点输出。

    role 用于检索层的权限过滤（与 retriever 的 ACL 两道闸门一致），
    由 build_workflow 在编译时从运行上下文带入，保证非 admin 触发者只能召回可见 chunk。
    """
    kb_id = _require_int(config, "kb_id")
    top_k = config.get("top_k")

    def run(state: WorkflowState) -> dict:
        input_val = _get_node_input(state, config, default_ref)
        rn_id = _start_node(run_id, node_id, "kb_retrieval", input_val)
        try:
            results = retrieve(kb_id, str(input_val), top_k, role=role)
            out = _finalize_node_output(node_id, results, config)
            out["steps"] = [f"kb_retrieval:{len(results)}"]
            _finish_node(rn_id, "success", json.dumps(out["output"], ensure_ascii=False))
            return out
        except Exception as e:
            _node_failed(rn_id, run_id, node_id, "kb_retrieval", e)
            raise

    return run


# 代码节点的执行外壳：把用户的片段包进一个从 stdin 读输入、把 result 打到 stdout 的程序。
# 用户写的仍是 "result = ..." 这种平铺语句，与原来 exec 的体验一致；差别在于它现在跑在子进程里。
# 末尾用 repr 的 JSON 形式回传：result 是字符串时原样给出，是 dict / list / 数字时保持结构，
# 由引擎侧 _finalize_node_output 照旧按 output_field 提取。
# 占位符用 %s 而不是 str.format：用户代码里到处是花括号（dict 字面量、f-string），
# 用 format 会被当成占位符解析，轻则报错重则把代码吃掉一段。
CODE_NODE_WRAPPER = '''
import json, sys

payload = json.loads(sys.stdin.read() or "{}")
input = payload.get("input")
output = input
result = None

%s

_value = result if result is not None else output
try:
    print(json.dumps(_value, ensure_ascii=False))
except (TypeError, ValueError):
    print(json.dumps(str(_value), ensure_ascii=False))
'''


def _make_code_node(config: dict, run_id: int, node_id: str, default_ref: str | None = None) -> Callable:
    """代码节点工厂：把用户配置的代码放进沙箱子进程执行，取 result（缺省用 output）作为节点输出。

    2026-11-05 起改走 runtime/sandbox（docs/15 WF-18 / D-33）。此前是进程内 exec 且放行完整
    __builtins__，等于让有工作流编辑权限的人读到进程环境里的数据库口令与 AES_KEY（docs/01 NFR-002）。
    现在：清空环境变量 + rlimit（CPU / 内存 / 文件大小 / 进程数）+ 超时强杀；Linux 且有 bwrap 时
    再加命名空间隔离（断网、只读系统目录、独立 /proc）。降级时 /system/status 会报 degraded。

    子进程只拿到 input 与写 stdout 的约定，拿不到 state、拿不到 session，也改不了运行记录；
    运行记录仍由引擎侧写（_start_node / _finish_node / _node_failed）。
    """
    code = config.get("code", "")

    def run(state: WorkflowState) -> dict:
        input_val = _get_node_input(state, config, default_ref)
        rn_id = _start_node(run_id, node_id, "code", input_val)
        try:
            script = CODE_NODE_WRAPPER % code
            result = sandbox.run_python(script, {"input": input_val})
            if not result.ok:
                raise BizError(500, f"代码执行失败：{result.error}")
            try:
                raw = json.loads(result.output)
            except json.JSONDecodeError as e:
                # 程序把结果 print 成了非 JSON（例如自己 print 了别的东西）：明确报错，
                # 不猜"大概想输出什么"，否则节点会拿着半截文本往下走
                raise BizError(500, f"代码执行结果不是合法 JSON：{result.output[:200]}") from e
            out = _finalize_node_output(node_id, raw, config)
            out["steps"] = [f"code:{result.mode}"] if result.mode == sandbox.MODE_BWRAP else ["code"]
            _finish_node(rn_id, "success", out["output"])
            return out
        except Exception as e:
            _node_failed(rn_id, run_id, node_id, "code", e)
            raise

    return run


def _make_http_node(config: dict, run_id: int, node_id: str, default_ref: str | None = None) -> Callable:
    """HTTP 节点工厂：按 config.url/method 调用外部接口（GET 参数走 query，其余走 JSON body）。

    超时取 error_handling.timeout_s（默认 30 秒，docs/15 WF-10；此前写死 30）；非 2xx 响应
    raise_for_status 抛异常走失败分支；响应按纯文本返回，需要结构化取数时配合节点的 output_field 提取。
    """
    url = _require_str(config, "url")
    method = config.get("method", "POST")
    # 出站白名单：与工具行同一套规则（空名单 = 拒绝）。地址由有编辑权限的人填，
    # 不给白名单就等于平台代他访问任意内网地址（2026-11-14 审计的 SSRF）
    allowed_hosts = config.get("allowed_hosts") or []
    # 配置已由图校验拦过；这里再解析一次拿超时，坏配置直接 400 而不是带着默认值跑
    policy = error_policy.parse_error_handling("http", config, node_id)
    timeout_s = policy.timeout_s if policy else error_policy.DEFAULT_TIMEOUT_S

    def run(state: WorkflowState) -> dict:
        input_val = _get_node_input(state, config, default_ref)
        rn_id = _start_node(run_id, node_id, "http", input_val)
        try:
            # 走公共出站闸门：先校验主机（拒内网、查白名单），再手工跟重定向并逐跳复核。
            # 不能直接 follow_redirects=True —— 对方 302 到 169.254.169.254 会绕过首跳检查。
            payload = {"params": {"input": input_val}} if str(method).upper() == "GET" else {"json": {"input": input_val}}
            resp = outbound.request_with_checked_redirects(url, allowed=allowed_hosts, method=method, timeout=timeout_s, **payload)
            resp.raise_for_status()
            raw = resp.text
            out = _finalize_node_output(node_id, raw, config)
            out["steps"] = ["http"]
            _finish_node(rn_id, "success", out["output"])
            return out
        except Exception as e:
            _node_failed(rn_id, run_id, node_id, "http", e)
            raise

    return run


def _make_loop_node(config: dict, run_id: int, node_id: str, default_ref: str | None = None,
                    body_first: bool = False) -> Callable:
    """循环节点：本节点自己计数并在节点内判定这一次是回环（loop）还是退出（exit），条件边只读判定结果。

    计数按节点分开（loop_counts[node_id]），退出时归零：2026-12-06 前所有循环共用一个 loop_index，
    第二个循环接着第一个的计数、循环体一次都不执行（docs/15 2.3 第 22 条）。

    「次数」= 循环体执行次数（docs/15 D-35）。同一个 count 在两种画法下要得到同样的次数：
    - 循环节点在前（开始 → 循环 →回环→ 循环体 → 循环）：第 1 次经过时循环体还没跑，第 count+1 次经过才退出；
    - 循环体在前（开始 → 循环体 → 循环 →回环→ 循环体）：循环体先跑了 1 次，第 count 次经过就该退出。
    此前统一按"经过 count 次退出"，前一种画法只跑 count-1 次。画法由 build_workflow 编译时判断（body_first）。

    配了 expression 时按表达式决定，表达式里的 loop_index 是本节点第几次经过；回环次数超过
    LOOP_MAX_ITERATIONS 直接失败 —— 写错的表达式会一直回环，此前要跑到 LangGraph 的递归上限（上万步、写上万条节点日志）才停。
    """
    count = int(config.get("count") or 1)
    expr = config.get("expression")

    def run(state: WorkflowState) -> dict:
        input_val = _get_node_input(state, config, default_ref)
        rn_id = _start_node(run_id, node_id, "loop", input_val)
        try:
            visits = int((state.get("loop_counts") or {}).get(node_id) or 0) + 1
            if expr:
                go = _eval_condition(expr, {**state, "loop_index": visits})
                if go and visits > settings.LOOP_MAX_ITERATIONS:
                    raise BizError(400, f"循环节点 {node_id} 已回环 {visits - 1} 次仍未满足退出条件，超过上限 {settings.LOOP_MAX_ITERATIONS} 次")
            else:
                go = visits < count if body_first else visits <= count
            decision = "loop" if go else "exit"
            _finish_node(rn_id, "success", {"iteration": visits, "decision": decision})
            return {
                "loop_index": visits,
                "loop_counts": {node_id: visits if go else 0},
                "loop_decisions": {node_id: decision},
                "steps": [f"loop:{visits}"],
            }
        except Exception as e:
            _node_failed(rn_id, run_id, node_id, "loop", e)
            raise

    return run


class ReviewRejected(Exception):
    """人工审核被驳回、且这个审核节点没有"驳回"分支：流程到此终止，运行收尾为 cancelled（docs/15 D-34）。

    2026-12-06 前驳回只是把 {"decision": "rejected"} 当节点输出往下传，下游照样执行、运行记 success，
    前端却提示"已拒绝"。画了驳回分支（出边 when=rejected）的审核节点不抛它，而是走那条边。
    不继承 BizError：它不是参数错误，而是审批人主动终止流程。
    """


def review_verdict(decision: Any) -> str:
    """把续跑带来的决策归一成 approved / rejected。

    只有明确的 {"decision": "rejected"} 才算驳回：续跑接口已按 {decision: approved|rejected} 校验，
    走到这里的其他形状只可能来自接口收紧前就中断、直接调引擎的旧路径，按通过处理，不会凭空驳回。
    """
    if isinstance(decision, dict) and decision.get("decision") == "rejected":
        return "rejected"
    return "approved"


def _make_review_node(config: dict, run_id: int, node_id: str, default_ref: str | None = None,
                      has_reject_branch: bool = False) -> Callable:
    """人工审核节点：interrupt 暂停，等待外部 resume（{"decision": "approved" | "rejected", "comment"?}）。

    通过：按出边继续。驳回：有驳回分支（has_reject_branch，由 build_workflow 按出边的 when 判断）就走那条边，
    没有就抛 ReviewRejected 终止整条运行。节点日志在两种结局下都记 success（审批本身完成了），终止原因写在运行记录上。
    """
    instruction = config.get("instruction", "请审核")

    def run(state: WorkflowState) -> dict:
        input_val = _get_node_input(state, config, default_ref)
        rn_id = _start_node(run_id, node_id, "human_review", input_val)
        try:
            decision = interrupt({
                "node_id": node_id,
                "instruction": instruction,
                "data": input_val,
            })
        except GraphInterrupt:
            # 暂停不是失败：把 running 日志标记为等待审核，resume 时会另起一条成功日志。
            # 只捕获 GraphInterrupt，其他异常走下面的失败分支，否则真故障会被伪装成"等待审核"。
            _finish_node(rn_id, "awaiting_review", input_val)
            raise
        except Exception as e:
            _node_failed(rn_id, run_id, node_id, "human_review", e)
            raise
        decision_str = json.dumps(decision, ensure_ascii=False, default=str)
        verdict = review_verdict(decision)
        out = _finalize_node_output(node_id, decision, config)
        out["review_result"] = decision_str
        out["review_decisions"] = {node_id: verdict}
        out["steps"] = [f"human_review:{decision_str}"]
        _finish_node(rn_id, "success", decision_str)
        if verdict == "rejected" and not has_reject_branch:
            comment = str(decision.get("comment") or "").strip() if isinstance(decision, dict) else ""
            raise ReviewRejected("审核驳回，流程已终止" + (f"：{comment}" if comment else ""))
        return out

    return run


def _make_start_node(config: dict, run_id: int, node_id: str, default_ref: str | None = None) -> Callable:
    """开始节点工厂：不改状态，只落一条 start 节点日志（入参已在 state.input 里，由 _resolve_ref 的 start 分支解析）。

    入参的校验与转换在 io_contract.build_initial_state 里完成（保存 / 运行 / 定时任务同一套规则）。
    刻意不往 node_outputs 里写 start：node_outputs 是"节点输出"的集合，塞进入参会让汇聚节点、
    调试面板这些按 node_outputs 渲染的地方多出一条冒充节点的记录。
    返回空增量而不是整个 state：steps 带 reducer，回传整个 state 会把已有轨迹再追加一遍。
    """

    def run(state: WorkflowState) -> dict:
        values = state.get("input")
        rn_id = _start_node(run_id, node_id, "start", values)
        _finish_node(rn_id, "success", values)
        return {}

    return run


def _make_end_node(config: dict, run_id: int, node_id: str, default_ref: str | None = None) -> Callable:
    """结束节点工厂：按 config.outputs 声明收集输出，落一条 end 节点日志（同 start，返回增量而非整个 state）。

    没声明输出时保持原行为（output 仍是上游最后一个节点的输出），存量图不受影响；
    声明了输出时 output 变成 {输出名: 值}，引用不到的字段为 None（与 {{node.x}} 取不到字段一致）。
    """

    def run(state: WorkflowState) -> dict:
        outputs = end_outputs({"nodes": [{"type": "end", "config": config}]})
        if not outputs:
            rn_id = _start_node(run_id, node_id, "end", state.get("output"))
            _finish_node(rn_id, "success", state.get("output"))
            return {}
        collected = {o.name: _resolve_ref(state, o.ref) for o in outputs}
        rn_id = _start_node(run_id, node_id, "end", collected)
        _finish_node(rn_id, "success", collected)
        return {"output": collected}

    return run


def _make_parallel_node(config: dict, run_id: int, node_id: str, default_ref: str | None = None) -> Callable:
    """并行节点（FR-029）：把输入透传为输出，各分支首节点默认取它；扇出由 build_workflow 按出边连线完成。"""

    def run(state: WorkflowState) -> dict:
        input_val = _get_node_input(state, config, default_ref)
        rn_id = _start_node(run_id, node_id, "parallel", input_val)
        _finish_node(rn_id, "success", input_val)
        return {"output": input_val, "node_outputs": {node_id: input_val}, "steps": ["parallel"]}

    return run


def _make_join_node(config: dict, run_id: int | None, node_id: str, predecessors: list[str]) -> Callable:
    """汇聚节点（FR-029）：等全部分支完成后（build_workflow 用列表边连入），
    把各分支末节点的输出收集成 {末节点 id: 输出} 作为本节点输出，并覆盖 state.output，
    之后的节点默认输入即该字典；output_field 仍可用于从中提取字段。
    并行超步内各分支对 output 的写入顺序不确定，所以 join 一定要重写 output，不能依赖"最后一个分支"。
    """

    def run(state: WorkflowState) -> dict:
        outputs = state.get("node_outputs") or {}
        collected = {pid: outputs.get(pid) for pid in predecessors}
        rn_id = _start_node(run_id, node_id, "join", collected)
        out = _finalize_node_output(node_id, collected, config)
        out["steps"] = ["join"]
        _finish_node(rn_id, "success", out["output"])
        return out

    return run


# 节点类型 → 工厂函数映射；未知节点类型回退到 start 工厂，保证任何图都能编译
NODE_BUILDERS = {
    "start": _make_start_node,
    "end": _make_end_node,
    "agent": _make_agent_node,
    "tool": _make_tool_node,
    "condition": _make_condition_node,
    "classifier": _make_classifier_node,
    "kb_retrieval": _make_kb_node,
    "code": _make_code_node,
    "http": _make_http_node,
    "loop": _make_loop_node,
    "human_review": _make_review_node,
    "parallel": _make_parallel_node,
    # join 需要前驱列表，在 build_workflow 里单独构造
}


# 能单独运行的节点（docs/15 WF-07）：输入就是一个值。审核、循环、并行、汇聚离开整张图没有意义
SINGLE_RUN_TYPES = ("agent", "tool", "kb_retrieval", "code", "http", "condition", "classifier")


def standalone_node(node: dict) -> dict:
    """把画布上的节点改成能单独运行的样子：输入由调用方直接给，不再按 input_ref 取；
    重试与超时照用，"失败后怎么办"去掉 —— 单独运行就是要看它本身成不成功。"""
    config = {k: v for k, v in (node.get("config") or {}).items() if k != "input_ref"}
    handling = config.get("error_handling")
    if isinstance(handling, dict):
        config["error_handling"] = {k: v for k, v in handling.items() if k not in ("on_error", "default_output")}
    return {**node, "config": config}


def run_single_node(node: dict, value: Any, role: str | None = None) -> dict:
    """单独运行一个节点（node 须先经 standalone_node）。返回 {status, output, output_original_length, error, duration_ms, token_usage}，
    输出与节点日志同一格式（JSON 文本，超长截断并标原长度）。节点失败是正常结果，不抛异常。"""
    ntype, config, nid = str(node.get("type")), node.get("config") or {}, str(node.get("id") or "node")
    if ntype == "kb_retrieval":
        fn = _make_kb_node(config, None, nid, role)
    elif ntype == "agent":
        fn = _make_agent_node(config, None, nid, role)
    else:
        fn = NODE_BUILDERS[ntype](config, None, nid)
    policy = error_policy.parse_error_handling(ntype, config, node_label(node))
    if policy is not None:
        fn = error_policy.wrap_with_error_handling(fn, policy=policy, node_type=ntype, node_id=nid, run_id=None,
                                                   mark_exception=_mark_node_exception)
    started = time.monotonic()
    result: dict[str, Any] = {"status": "success", "output": None, "output_original_length": None, "error": None, "token_usage": {}}
    try:
        delta = fn({"input": value, "output": value, "vars": {}})
    except Exception as e:  # 节点函数已经打过带堆栈的日志（_node_failed），这里把原因交给调用方显示
        result.update(status="failed", error=str(e)[:1000])
    else:
        # 条件与分类节点不写 output（它们只分流），结果各在自己的键里
        if ntype == "condition":
            shown = delta["condition_result"]
        else:
            shown = delta["node_outputs"][nid] if ntype == "classifier" else delta.get("output")
        payload = _log_payload(shown)
        result.update(output=payload["data"], output_original_length=payload.get("original_length"),
                      token_usage=next(iter((delta.get("usage_by_model") or {}).values()), {}))
    result["duration_ms"] = int((time.monotonic() - started) * 1000)
    return result


def _loop_body_first(loop_id: str, loop_target: str | None, start_ids: list[str], edges: list[dict]) -> bool:
    """循环体是否画在循环节点之前：从开始节点出发、不经过循环节点就能走到回环边的目标，即为"循环体在前"。

    两种画法对"次数"的判定差 1（见 _make_loop_node）。只看图结构、编译时算一次，运行时不再遍历。
    """
    if not loop_target:
        return False
    adjacency: dict[str, list[str]] = defaultdict(list)
    for e in edges:
        adjacency[e.get("from")].append(e.get("to"))
    seen: set[str] = set()
    stack = list(start_ids)
    while stack:
        current = stack.pop()
        if current in seen or current == loop_id:
            continue
        seen.add(current)
        stack.extend(adjacency.get(current, []))
    return loop_target in seen


def _branch_mapping(routes: dict[str, str], source_type: str, by_id: dict) -> dict[Hashable, str]:
    """分支值 → 目标节点。没画（或指向不存在节点）的分支接到 END：流程在这里正常结束。

    2026-12-06 前条件 / 循环边只放画了的分支，路由到没画的分支时 LangGraph 抛 KeyError: 'false'，
    整条运行失败且报错看不出原因；只画 true 的条件、不画 exit 的循环都是常见写法。
    标成 dict[Hashable, str]：add_conditional_edges 的形参就是这个类型，dict 的键类型不变（invariant），
    推导式推出的 dict[str, str] 不能自动兼容。
    """
    return {b: routes[b] if routes.get(b) in by_id else END for b in BRANCH_VALUES[source_type][1]}


def _error_branch_mapping(routes: dict[str, str], by_id: dict) -> dict[Hashable, str]:
    """on_error=branch 节点的两路（成功 ok / 失败 error）→ 目标节点。没画的那一路接到 END，与 _branch_mapping 同口径。"""
    return {value: routes[value] if routes.get(value) in by_id else END for value in ("ok", "error")}


def build_workflow(graph_data: dict, run_id: int | None = None, role: str | None = None,
                   checkpointer: BaseCheckpointSaver | None = None):
    """把数据库 graph JSON（nodes/edges）编译成 LangGraph 可执行图。

    图校验（并行 / 汇聚结构）在这里兜底：服务层保存与运行前已显式校验并返回 400，
    这里抛出的 BizError 只会被 execute_workflow 吞成 failed（定时任务等无调用方的路径）。

    checkpointer 默认每次新建一个 Postgres saver（共用进程级连接池，各自一把锁）。不共用同一个 saver 的理由：
    saver 的读写都在自己的 threading.Lock 里串行，多图共用一个实例会让同时跑的工作流在检查点读写上互相排队。
    显式传入的用法只有测试（要塞一个内存实现或记录调用）。
    """
    errors = validate_graph(graph_data)
    if errors:
        raise BizError(400, "图校验失败：" + "；".join(errors))
    nodes = graph_data.get("nodes") or []
    edges = graph_data.get("edges") or []
    by_id = {n["id"]: n for n in nodes}
    # 并行分支内节点的默认输入来源（分支首节点 → parallel，其余 → 本分支前驱）；分支外的节点没有，走 output 回退
    default_refs = branch_predecessors(graph_data)
    join_preds = join_predecessors(graph_data)

    start_ids = [n["id"] for n in nodes if n.get("type") == "start"]
    end_ids = [n["id"] for n in nodes if n.get("type") == "end"]
    cond_ids = {n["id"] for n in nodes if n.get("type") == "condition"}
    loop_ids = {n["id"] for n in nodes if n.get("type") == "loop"}
    review_ids = {n["id"] for n in nodes if n.get("type") == "human_review"}
    join_ids = set(join_preds)

    # 先把条件 / 循环 / 审核节点的出边按分支值收集成路由映射，这几类节点的边不直接连，见下方的条件边。
    # 分支值的取值与未填时的默认值见 validation.BRANCH_VALUES（条件 true / false，循环 loop / exit，
    # 审核 approved / rejected）；validate_graph 已保证取值合法、每个分支至多一条
    cond_routes: dict[str, dict[str, str]] = {}
    loop_routes: dict[str, dict[str, str]] = {}
    review_routes: dict[str, dict[str, str]] = {}
    for e in edges:
        src, dst = e.get("from"), e.get("to")
        if src in cond_ids:
            cond_routes.setdefault(src, {})[edge_branch(e, "condition")] = dst
        elif src in loop_ids:
            loop_routes.setdefault(src, {})[edge_branch(e, "loop")] = dst
        elif src in review_ids:
            review_routes.setdefault(src, {})[edge_branch(e, "human_review")] = dst
    # 画了驳回分支的审核节点按结论路由；没画的照旧直连出边，驳回时由节点自己终止流程（ReviewRejected）
    branching_reviews = {rid for rid, routes in review_routes.items() if "rejected" in routes}
    body_first = {lid: _loop_body_first(lid, routes.get("loop"), start_ids, edges) for lid, routes in loop_routes.items()}

    # 失败处理（docs/15 WF-10）：解析在 error_policy，这里只接线。on_error=branch 的节点出边不直连，
    # 改成"成功 / 失败"两路的条件边（失败分支 when=error）
    policies: dict[str, error_policy.ErrorPolicy] = {}
    for n in nodes:
        policy = error_policy.parse_error_handling(n.get("type"), n.get("config") or {}, node_label(n))
        if policy is not None:
            policies[n["id"]] = policy
    branch_ids = {nid for nid, policy in policies.items() if policy.on_error == "branch"}
    error_routes: dict[str, dict[str, str]] = {}
    # 问题分类节点（docs/15 WF-15）：分支值是类别编号，每个节点各不相同，不在 BRANCH_VALUES 表里
    classifier_branches = {n["id"]: classifier.branch_names(n.get("config")) for n in nodes if n.get("type") == "classifier"}
    classifier_routes: dict[str, dict[str, str]] = {}
    for e in edges:
        if e.get("from") in branch_ids:
            error_routes.setdefault(e.get("from"), {})["error" if e.get("when") == "error" else "ok"] = e.get("to")
        elif e.get("from") in classifier_branches:
            classifier_routes.setdefault(e.get("from"), {})[str(e.get("when"))] = e.get("to")

    g = StateGraph(WorkflowState)
    for n in nodes:
        ntype, nid, config = n.get("type"), n["id"], n.get("config") or {}
        if ntype == "kb_retrieval":
            # 知识库检索节点需要携带触发者角色做权限过滤
            node_fn = _make_kb_node(config, run_id, nid, role, default_ref=default_refs.get(nid))
        elif ntype == "agent":
            # 智能体节点检索它绑定的知识库，同样按触发者角色过滤
            node_fn = _make_agent_node(config, run_id, nid, role, default_ref=default_refs.get(nid))
        elif ntype == "join":
            node_fn = _make_join_node(config, run_id, nid, join_preds.get(nid, []))
        elif ntype == "loop":
            node_fn = _make_loop_node(config, run_id, nid, default_ref=default_refs.get(nid),
                                      body_first=body_first.get(nid, False))
        elif ntype == "human_review":
            node_fn = _make_review_node(config, run_id, nid, default_ref=default_refs.get(nid),
                                        has_reject_branch=nid in branching_reviews)
        else:
            node_fn = NODE_BUILDERS.get(ntype, _make_start_node)(config, run_id, nid, default_ref=default_refs.get(nid))
        policy = policies.get(nid)
        if policy is not None:
            # 重试与失败后处理包在节点函数外面（日志仍由各节点函数按 _start_node 写）
            node_fn = error_policy.wrap_with_error_handling(
                node_fn, policy=policy, node_type=ntype, node_id=nid, run_id=run_id,
                mark_exception=_mark_node_exception)
        # 每个节点都套一层取消检查（WF-05）：命中后不再写节点日志、不再往下跑。
        g.add_node(nid, _guarded(run_id, node_fn, node_title(n)))

    for e in edges:
        src, dst = e.get("from"), e.get("to")
        if src in cond_ids or src in loop_ids or src in branching_reviews or src in branch_ids or src in classifier_branches:
            # 条件 / 循环 / 分类节点、带驳回分支的审核节点、走失败分支的动作节点的边已在上面收集，跳过以免重复连接
            continue
        if dst in join_ids:
            # 汇聚节点的入边下面按列表一次性连：逐条 add_edge 会让 join 在每条分支完成时各跑一次
            continue
        # parallel 的多条出边就是普通直连边：LangGraph 对同一节点的多条出边天然在下一超步并发执行
        g.add_edge(src, dst)

    for jid, preds in join_preds.items():
        # 列表边：等全部前驱（各分支末节点）完成后再执行 join
        g.add_edge(preds, jid)

    for cid, routes in cond_routes.items():
        # 条件边：按 state.condition_result 路由 true / false（条件节点执行完立刻路由，读到的就是它刚写的结果）
        g.add_conditional_edges(cid, lambda s: "true" if s.get("condition_result") else "false",
                                _branch_mapping(routes, "condition", by_id))

    for lid, routes in loop_routes.items():
        # 循环边只读循环节点自己写下的判定（loop / exit），不在边上重新求值：
        # 计数与表达式都在节点里算，边上再算一次就会和节点日志里记的不一致。默认参数绑定避免闭包共享最后一个 lid
        g.add_conditional_edges(lid, lambda s, _id=lid: (s.get("loop_decisions") or {}).get(_id, "exit"),
                                _branch_mapping(routes, "loop", by_id))

    for rid in branching_reviews:
        # 画了驳回分支的审核节点按结论二选一；没画通过分支（只画了驳回）时，通过就是流程结束
        g.add_conditional_edges(rid, lambda s, _id=rid: (s.get("review_decisions") or {}).get(_id, "approved"),
                                _branch_mapping(review_routes[rid], "human_review", by_id))

    for nid in branch_ids:
        # 走失败分支的动作节点：按节点自己写下的结果（ok / error）二选一，没画的那一路流程结束
        g.add_conditional_edges(nid, lambda s, _id=nid: (s.get("node_routes") or {}).get(_id, "ok"),
                                _error_branch_mapping(error_routes.get(nid, {}), by_id))

    for nid, names in classifier_branches.items():
        # 分类节点：按选中的类别编号走，没连线的类别流程在这里结束（与 _branch_mapping 同口径）
        routes = classifier_routes.get(nid, {})
        mapping: dict[Hashable, str] = {b: routes[b] if routes.get(b) in by_id else END for b in names}
        g.add_conditional_edges(nid, lambda s, _id=nid: (s.get("node_routes") or {}).get(_id, classifier.OTHER), mapping)

    # 把 start/end 节点接到图的入口与出口；同类型多个时全部接入
    for sid in start_ids:
        g.add_edge(START, sid)
    for eid in end_ids:
        g.add_edge(eid, END)

    return g.compile(checkpointer=checkpointer if checkpointer is not None else new_saver())
