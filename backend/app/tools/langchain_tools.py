import asyncio
import json
import logging
from collections.abc import Callable, Coroutine
from typing import Any

from langchain_core.tools import StructuredTool
from pydantic import ValidationError

from app.core.exceptions import BizError
from app.db.models import Tool
from app.services import skill_resource
from app.services.skill_resource import SCRIPT_SUFFIXES
from app.tools.builtin import BUILTIN_TOOLS
from app.tools.executor import execute_tool
from app.tools.permission import ToolCallContext
from app.tools.schema import ToolParameters, build_args_model, format_validation_error, parse_parameters

logger = logging.getLogger(__name__)


def _build_run_skill_script(skills: list):
    """把本次装配的技能做成 run_skill_script 工具（docs/17 §4.5，P2.6）。

    与 load_skill 同一条白名单：只在装配时给的这些技能里找脚本，路径也必须落在该技能的
    resources 里。模型传别处的路径一律「脚本不存在」—— 不做这个限制，参数就是模型生成的，
    等于把整个对象存储变成它的文件系统。

    input 是给脚本的入参（任意 JSON），脚本从 stdin 读 {"input": ...}、把结果 JSON 打 stdout。
    """
    by_name = {s.name: s for s in skills}

    def _run(skill: str, path: str, input: str = "") -> str:
        s = by_name.get(skill)
        if s is None:
            logger.warning("run_skill_script 请求了未绑定的技能：%r（本次可用 %s）", skill, sorted(by_name))
            return f"技能不存在：{skill}"
        try:
            payload = {"input": json.loads(input) if input else None}
        except json.JSONDecodeError:
            # 模型传了非 JSON 的字符串时按纯文本给进去，比直接报错更有用；同时留痕便于发现它总是传错
            logger.info("run_skill_script 的 input 不是 JSON，按纯文本传入：%r", input[:80])
            payload = {"input": input}
        try:
            result = skill_resource.run_script(s, path, payload)
        except BizError as e:
            # 路径非法 / 脚本不在这个技能里：回给模型让它换路径，不抛异常。
            # 抛出去会被 LangGraph 标成工具 error 并中断这一轮，而这是模型可以自己纠正的输入错误。
            logger.warning("run_skill_script 拒绝 skill=%s path=%r：%s", skill, path, e.detail)
            return json.dumps({"error": e.detail}, ensure_ascii=False)
        if not result.ok:
            logger.warning("技能脚本执行失败 skill=%s path=%s mode=%s error=%s", skill, path, result.mode, result.error)
            return json.dumps({"error": result.error, "stderr": result.stderr[:1000]}, ensure_ascii=False)
        return result.output.strip() or json.dumps({"error": "脚本没有输出"}, ensure_ascii=False)

    return StructuredTool.from_function(
        name="run_skill_script",
        description=(
            "执行某个技能自带的脚本（仅 .py）。参数 skill 取【可用技能】里的名字，path 是该技能资源里的脚本文件名，"
            "input 是传给脚本的入参（字符串，会作为 JSON 解析）。脚本从 stdin 读 {\"input\": ...}、把结果 JSON 打到 stdout。"
        ),
        func=_run,
    )


def _build_load_skill(skills: list):
    """把本次装配的技能做成 load_skill 工具（docs/17 §4.4 第 2 条）。

    **白名单必须判，不能只靠"模型应该只传目录里的名字"**：工具参数是模型生成的，
    没有约束它可以传任意字符串，不判就等于给了一个读全库技能的越权入口（docs/17 §4.4 第 2 条）。
    判定点就在装配：白名单在闭包里定死，只有这些技能，模型传别的名字一律「技能不存在」；
    不在执行时查库、也不按名字全局搜。

    未绑定 / 不存在 / 已停用返回同一句「技能不存在」，不区分原因 —— 区分了就等于告诉模型
    "这个技能存在但你不能看"，等于把技能清单泄露出去。

    技能正文装配时已经取过（目录与常驻正文都要用），这里复用同一份，不多查一次库。
    """
    by_name = {s.name: s for s in skills}

    def _load(name: str) -> str:
        s = by_name.get(name)
        if s is None:
            # 不区分「不存在」与「没绑定」：区分了等于告诉模型哪些技能存在但读不到，把清单泄露出去
            logger.warning("load_skill 请求了未绑定的技能：%r（本次可用 %s）", name, sorted(by_name))
            return f"技能不存在：{name}"
        return s.content

    return StructuredTool.from_function(
        name="load_skill",
        description="加载一份操作手册的正文。遇到【可用技能】目录里列出的任务时先调用它取正文，再按里面的步骤做。参数 name 取目录里列出的名字。",
        func=_load,
    )


def _blocking(run: Callable[..., Coroutine[Any, Any, str]]) -> Callable[..., str]:
    """异步实现的同步入口。对话走异步图，直接用协程；工作流的智能体节点是同步图，LangChain 只认 func，
    不给就报"does not support sync invocation"。同步图在线程里执行工具，没有正在跑的事件循环，可以直接 asyncio.run。"""
    def _call(**kwargs) -> str:
        return asyncio.run(run(**kwargs))
    return _call


def _build_http_tool(t: Tool, ctx: ToolCallContext | None = None):
    """把 DB 中的 HTTP 工具转成 LangChain StructuredTool（FR-030）。

    按 config.parameters 生成 args_schema，模型看到参数名 / 类型 / 必填 / 枚举并以结构化参数调用；
    未声明参数的工具暴露为无参数工具，模型只能以 {} 调用。
    参数不符合声明时不抛异常中断对话：校验错误作为工具结果回给模型让它纠正，同时打 WARN 留痕。
    ctx 是这次装配的来源（对话 / 调试 / 分享），执行闸门据此判定（docs/16 P3a）。
    """
    try:
        parameters = parse_parameters(t.config)
    except ValidationError as e:
        # 库里的声明不合法（绕过接口直接写库）：按无参数工具暴露，不让一个坏工具拖垮整个对话
        logger.warning("工具 %s 的参数声明不合法，按无参数工具暴露：%s", t.name, format_validation_error(e))
        parameters = ToolParameters()

    async def _run(**kwargs) -> str:
        # 走 execute_tool 而不是 _execute_http：闸门在 execute_tool 的中间件链里，
        # 直调 _execute_http 会绕过它（docs/16 P1 第 3 步把两条入口合成一条）。
        # LangChain 会把可选参数的默认 None 一并传进来，不过滤会变成 ?days= 这种空查询参数
        result = await execute_tool(t, {k: v for k, v in kwargs.items() if v is not None}, ctx)
        return json.dumps(result, ensure_ascii=False)

    def _on_validation_error(e: ValidationError) -> str:
        logger.warning("工具 %s 收到不符合声明的参数：%s", t.name, format_validation_error(e))
        return f"参数校验失败：{format_validation_error(e)}"

    return StructuredTool.from_function(
        name=t.name,
        description=t.description,
        func=_blocking(_run),
        coroutine=_run,
        args_schema=build_args_model(parameters, f"{t.name}_args"),
        handle_validation_error=_on_validation_error,
    )


def _build_builtin(t: Tool, ctx: ToolCallContext | None = None):
    """把一行内置工具包装成 LangChain StructuredTool。实现与参数声明取自 tools/builtin.py，与工具页展示、工作流执行的是同一份；
    给模型看的说明用工具行自己的（工具页能改），没填才用目录里的。
    名字不在目录里返回 None（库里残留了已删掉的工具名时不至于让整轮装配炸掉）。
    ctx 与 HTTP 工具的一样：执行走 execute_tool，判定与留痕才不会漏掉内置工具（docs/15 RS-09）。
    """
    spec = BUILTIN_TOOLS.get(t.name)
    if spec is None:
        logger.warning("未知的内置工具名，跳过装配：%s", t.name)
        return None

    async def _run(**kwargs) -> str:
        result = await execute_tool(t, {k: v for k, v in kwargs.items() if v is not None}, ctx)
        return json.dumps(result, ensure_ascii=False)

    return StructuredTool.from_function(
        name=t.name,
        description=t.description or spec.description,
        func=_blocking(_run),
        coroutine=_run,
        args_schema=build_args_model(ToolParameters(**spec.parameters), f"{t.name}_args"),
    )


def build_tools(tool_dbs: list, *, source: str = "chat", agent_id: int | None = None, run_id: int | None = None,
                skills: list | None = None) -> list:
    """组装智能体可用的工具列表：只有绑定了且启用的，内置、HTTP、MCP 一视同仁（docs/15 AG-08）。什么都没绑就是空列表，
    发给模型的请求里不带工具声明 —— 首字节明显更快。2026-12-25 前时间与计算器不管绑没绑都会挂上，工具页停用不掉。
    停用的工具仍绑定在智能体上，但不暴露给模型（工具页的启停开关就是靠这里生效）。

    source / agent_id / run_id 在装配时定死、随工具对象带进一次对话，执行时不再猜：一次对话的来源不会
    中途变化，而执行那一刻（模型决定调用哪个工具）拿不到可靠的来源信息，只能靠闭包提前传进来。
    它们不影响暴露哪些工具，只用于执行闸门判定与拒绝留痕（docs/16 P3a）。

    skills 是本次装配的已启用技能行（docs/17 §4）：非空时追加 load_skill，白名单就是这份列表。
    不传或空列表时不追加 —— 没绑技能的智能体不该看到一个永远返回「技能不存在」的工具，那只会诱导模型乱试。
    """
    tools = []
    for t in tool_dbs:
        if not t.is_enabled:
            # 停用的工具仍绑在智能体上，但不暴露给模型（工具页的启停开关靠这里生效）
            continue
        ctx = ToolCallContext(tool=t, source=source, agent_id=agent_id, run_id=run_id)
        if t.type == "builtin":
            wrapped = _build_builtin(t, ctx)
            if wrapped is not None:
                tools.append(wrapped)
            continue
        # HTTP 与 MCP 共用同一个包装：两者的差别只在 execute_tool 的分发分支里，
        # 参数声明、闸门、留痕都一样（docs/17 §5.2 选了"并入 tools 表"正是为了这个）
        tools.append(_build_http_tool(t, ctx))
    if skills:
        tools.append(_build_load_skill(skills))
        # 只有真的登记了 .py 资源的技能才给执行工具：一个永远返回「脚本不存在」的工具只会诱导模型乱试
        if any(r.get("name", "").endswith(SCRIPT_SUFFIXES) for s in skills for r in (s.resources or [])):
            tools.append(_build_run_skill_script(skills))
    return tools
