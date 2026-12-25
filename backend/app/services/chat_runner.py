"""对话执行器：一轮对话的流式执行，逐个产出统一的事件字典（citations / delta / tool_call / tool_result / done / error）。

路由只负责把事件转成 SSE 帧（docs/04 第 5 节）。登录对话、API Key 对话与分享访客走 stream_chat（访客的事件再经
share_service.guest_events 裁剪，docs/15 3.6），装配页调试走 stream_debug（docs/15 3.4，多出 prompt 与 trace 事件）；两者共用 _agent_events 这一个模型与工具循环，
所以执行逻辑不写在路由里（06 第 1 节：路由不写业务）。
调用前由 chat_service.prepare_chat / prepare_debug 建好运行记录：入参与归属类错误要在建流之前以 HTTP 状态码返回，不进事件流。
"""
import json
import logging
import time
import warnings
from collections.abc import AsyncGenerator, AsyncIterator
from dataclasses import dataclass

from langchain_core.messages import AIMessageChunk, ToolMessage
from langchain_core.runnables import RunnableConfig
from langgraph.prebuilt import create_react_agent
from starlette.concurrency import run_in_threadpool

from app.config import settings
from app.core.audit import record_audit
from app.core.exceptions import BizError
from app.core.limits import TOOL_RESULT_STORE_CHARS
from app.core.request_context import get_client_ip, get_request_id
from app.db.models import Run, User
from app.db.session import SessionLocal
from app.model_gateway.gateway import ModelCall, astream_with_fallback
from app.runtime.fallback import record_model_switch
from app.services import chat_extras, chat_service, run_service
from app.services.chat_events import EventStream, StreamState, apply_event
from app.services.middleware import RoundGuardMiddleware, ToolRoundsExceeded, TraceMiddleware, apply_system_prompt, chain_hooks
from app.workflow import cancel as run_cancel
from app.workflow.checkpointer import delete_thread_safely

warnings.filterwarnings("ignore", message=".*create_react_agent.*")
logger = logging.getLogger(__name__)

DEBUG_TOOL_RESULT_CHARS = 4000  # 调试放宽，便于看完整结果（docs/15 3.4）
# 检索审计里提问的保留字数（docs/15 OP-18）：够定位是哪一问，又不把整段提问（可能含个人信息）长期存进审计表
RETRIEVAL_AUDIT_QUERY_CHARS = 200
PROMPT_EVENT_MAX_CHARS = 20000  # prompt 事件里的系统提示词截断长度（含注入的参考片段）
CANCELLED_MESSAGE = "这条回答已被停止"  # 分享访客也会看到，share_service.GUEST_SAFE_ERRORS 里有同一句


@dataclass(frozen=True)
class ChatTurn:
    """智能体对话一轮的执行参数；conversation_id / run_id / agent_version 由 prepare_chat 事先定好，
    构建上下文按同一版本取配置。模型对话与工作流对话各有自己的 Turn（见本文件末尾）。"""

    agent_id: int
    user_id: int
    role: str | None  # 检索鉴权用的角色；分享的匿名访客为 None，只放行公开库（docs/15 3.6）
    message: str
    conversation_id: int
    run_id: int
    agent_version: int
    kb_scope: list | None = None  # API Key 对话时为 Key 的 kb_ids，检索按 Key 的范围放行（docs/15 3.7.1）；登录对话为 None
    allow_http_tools: bool = True  # 分享访客按分享配置（默认不装配 HTTP 工具，docs/15 3.6）
    source: str = "chat"  # 工具闸门与留痕用的来源：chat / api_key / share（docs/16 P3a）
    user_message_id: int | None = None  # 这一轮问题的用户消息 id，随 done / error 下发（PreparedTurn 的同名字段）


def _audit_retrieval(db, turn, ctx: chat_service.ChatContext, ip: str | None, source: str | None = None) -> None:
    """检索鉴权留痕：召回的 chunk_id、鉴权剔除数、重排方式、检索不了的库。走 record_audit 才带得上来源 IP（2026-09-25 前直接写 AuditLog，ip 恒为空）。
    装配页调试的检索同样留痕（source=debug），调试也是一次真实的知识库访问。

    只在本轮确实检索过知识库时写（docs/15 OP-18）：2026-12-06 前没绑知识库的对话也每轮写一条，
    审计表被"没有检索的检索记录"淹没，还把每句提问的全文存了进去。提问只留前 RETRIEVAL_AUDIT_QUERY_CHARS 字。"""
    if not ctx.kb_searched:
        return
    detail = {"query": turn.message[:RETRIEVAL_AUDIT_QUERY_CHARS], "recalled_chunk_ids": [c["chunk_id"] for c in ctx.citations],
              "acl_rejected": ctx.acl_rejected, "rerank_mode": ctx.rerank_mode}
    if ctx.kb_unsearchable:
        # 库不可检索（向量模型被停用/删除）不是报错而是"安静地少了一段召回"，
        # 只留在日志里等于没人看得见；审计详情能按 rag_retrieve 查到具体是哪个库、为什么。
        detail["kb_unsearchable"] = ctx.kb_unsearchable
    if source:
        detail["source"] = source
    record_audit(db, db.get(User, turn.user_id), "rag_retrieve", "agent", turn.agent_id, detail, ip)


def error_status(e: Exception) -> int:
    """异常 → 下发给调用方的 HTTP 状态码（非流式对话用，docs/15 PB-10「失败按 HTTP 状态码」）。

    流式对话只能把错误塞进事件里（响应头已经发出去了），非流式可以直接用状态码，
    调用方不必解析 body 才知道是熔断还是参数错。两者共用同一个映射：
    BizError 自带状态码（熔断是 503、业务校验是 400），工具轮数超限是 400，其余按 500。
    """
    if isinstance(e, BizError):
        return e.status_code
    if isinstance(e, ToolRoundsExceeded):
        return 400
    return 500


def public_error(e: Exception) -> str:
    """下发给调用方的错误文案。BizError 与工具轮数超限本来就是写给用户看的，原样下发；
    其余一律固定文案 + trace_id —— 异常原文可能含内部地址或上游返回的整页 HTML，只进日志与运行记录。"""
    if isinstance(e, BizError):
        return e.detail
    if isinstance(e, ToolRoundsExceeded):
        return str(e)
    return f"生成失败，请稍后重试（trace: {get_request_id()}）"


def _finished_reason(e: Exception) -> str:
    """事件层的结束原因（docs/16 P0）：工具轮数超限单独一个值，其余业务与内部异常都是 error。
    用户主动停止不发事件（客户端已断连），由前端本地收尾为 interrupted。"""
    return "exceed_max_iters" if isinstance(e, ToolRoundsExceeded) else "error"


def _fail_turn(db, run_id: int, conversation_id: int, state: StreamState, e: Exception, *,
               citations: list, tool_calls: list) -> int | None:
    """一轮对话出错时的收尾（docs/15 CH-06）：落一条 failed 回答（正文是已生成的部分，error 是脱敏文案）、运行记录置 failed，
    返回这条回答的 id。三种对话共用。

    收尾本身出错时只记日志、返回 None，由调用方照常下发 error 事件 —— 不能让"收尾失败"吞掉"这一轮失败了"；
    调用方据 None 保持 finished=False，finally 里按中断再收一次尾，运行记录不会一直停在 running（那会让会话 409 一小时）。
    """
    try:
        msg = chat_service.finalize_failed_chat(db, run_id, conversation_id, state.content, citations, tool_calls,
                                                error=e.detail if isinstance(e, BizError) else str(e),
                                                public_error=public_error(e), reasoning=state.reasoning)
    except Exception:
        logger.exception("对话失败收尾出错 run_id=%s", run_id)
        return None
    return msg.id if msg else None


def _tool_result_state(result: str, langchain_status: str) -> str:
    """工具结果的终态：被执行闸门拒绝（{"denied": true}）单独一个值，与执行失败分开。

    为什么不能只看 LangChain 的 status：被闸门拒绝的工具对 LangChain 来说是"成功执行并返回了
    一段 JSON"，status 仍是 success；不解析内容就分不出"没让调"和"调完了但结果里有 error"。
    这里拿到的 result 是下发口径（≤200 字），被拒的文案很短，不会被截断到解析失败。
    """
    try:
        parsed = json.loads(result)
    except (json.JSONDecodeError, TypeError):
        parsed = None
    if isinstance(parsed, dict) and parsed.get("denied") is True:
        return "denied"
    return "error" if langchain_status == "error" else "done"


async def _agent_events(ctx: chat_service.ChatContext, state: StreamState, events: EventStream, started: float, *,
                        run_id: int | None, tool_result_chars: int, trace: bool, source: str = "chat") -> AsyncIterator[dict]:
    """模型与工具循环：产出 delta / tool_call / tool_result（trace=True 时另产出 llm 与 tool 两类 trace 事件）。
    结果经 apply_event 累积进 state（落库用），每条事件由 events 补 seq / reply_id；异常原样抛出，由调用方按线上或调试各自收尾。

    每条消息类事件都是"emit 补信封 → apply_event 累积 → yield 下发"三步相邻出现。漏掉中间那步不会报错，
    只会让落库与事件重建少一段内容（静默失效），改动这里时三行要一起看。

    source 只决定模型调用日志里记成哪种用途（debug → 调试，其余 → 对话），不影响执行。
    run_id 为空表示没有运行记录的入口（提示词调试台）：没有可取消的运行，也不会配备用模型。"""
    max_rounds = ctx.max_tool_rounds or settings.TOOL_CALL_MAX_ROUNDS
    # 中间件装配（docs/16 P1）。本步只把轮数守卫搬进来，它走 post_model_hook（模型返回后、工具执行前）。
    # pre_model_hook 现在没有实现者，chain_hooks 返回 None，create_react_agent 不建那个节点——
    # 所以这一步与搬迁前行为完全一致；trace 与工具闸门仍在原位，等后续步骤再搬。
    middlewares = [RoundGuardMiddleware(max_rounds)]
    # 工具参数按 (模型调用 id, 分块序号) 累积：每次模型调用的序号都从 0 开始，只按序号累积会把第二轮的参数拼到第一轮后面
    #（2026-09-29 前第二轮起的 tool_call 事件参数显示成 _raw 乱码；实际执行用的是模型解析好的参数，不受影响）
    tool_call_acc: dict[tuple, dict] = {}
    tool_call_by_id: dict[str, tuple] = {}
    # 已下发过的工具调用 id。同一次调用可能被报两遍：完整 chunk 的 tool_calls 一遍、ToolMessage
    # 分支用累积参数再拼一遍。不去重的话前端会出现两张同名卡片，事件重建也会多出一条 tool_call；
    # 去重后以先到的为准，后到的参数更完整时由 apply_event 覆盖（见 chat_events）。
    announced: set[str] = set()
    tracer = TraceMiddleware(ctx.model) if trace else None
    # 每轮工具调用走 agent → post_model_hook → tools 三步；上限留足余量，守卫先于它触发，它只兜底其他死循环
    # 标成 RunnableConfig：字面量 dict 会被推成 dict[str, int]，而 RunnableConfig 是 TypedDict，
    # dict[str, int] 满足不了它（键名与取值都不是任意字符串/整数）。
    config: RunnableConfig = {"recursion_limit": 3 * max_rounds + 10}
    # 熔断包装：打开期直接抛 503；首个 chunk 视为成功，建立流之前的异常计入失败
    # 带上 run_id：模型调用日志靠它归到某次运行上（运行详情的「模型调用」页签按它查）。
    # 不带的话日志只能靠时间猜，一次运行里有多次调用时分不清谁是谁。
    # 主模型在第一个分块之前失败时切到备用模型重来（docs/15 RS-03）：图随模型重建，此时还没有任何事件下发
    def _open_stream(llm):
        graph = create_react_agent(
            llm, ctx.tools, prompt=apply_system_prompt(middlewares, ctx.system_prompt),
            pre_model_hook=chain_hooks(middlewares, "pre_model_hook"),
            post_model_hook=chain_hooks(middlewares, "post_model_hook"),
        )
        return graph.astream({"messages": ctx.history_messages}, config=config, stream_mode="messages")

    async def _on_switch(_reason: BaseException) -> None:
        assert run_id is not None  # 没有运行记录的入口不配备用模型，走不到这里
        primary_id = ctx.model.id
        ctx.switch_to_fallback()
        if tracer:
            tracer.model = ctx.model
        await run_in_threadpool(record_model_switch, run_id, primary_id, ctx.model.id)

    llm_stream = astream_with_fallback(ModelCall(ctx.model, ctx.llm), ctx.fallback, _open_stream, on_switch=_on_switch,
                                       purpose="debug" if source == "debug" else "chat", run_id=run_id)
    async for chunk, _meta in llm_stream:
        run_cancel.raise_if_cancelled(run_id)  # 运行记录页点了取消：在下一段内容到来时停下
        if isinstance(chunk, AIMessageChunk):
            call_id = chunk.id or "_"

            # 推理内容（思维链）：DeepSeek 系放 additional_kwargs.reasoning_content，
            # 部分兼容端点用 reasoning / thinking。它不是回答正文，单独走 reasoning 事件，
            # 前端折叠展示；没有就是空串，不发事件。
            extra = getattr(chunk, "additional_kwargs", None) or {}
            reasoning_delta = extra.get("reasoning_content") or extra.get("reasoning") or extra.get("thinking") or ""
            if isinstance(reasoning_delta, str) and reasoning_delta:
                reasoning_event = events.emit("reasoning", content=reasoning_delta, call_id=call_id)
                apply_event(state, reasoning_event)
                yield reasoning_event

            delta = chunk.content if isinstance(chunk.content, str) else ""
            if delta:
                if state.first_token_ms is None:
                    state.first_token_ms = int((time.perf_counter() - started) * 1000)
                # call_id 让下游能把 delta 归到某一次模型调用（同一轮里模型可能被调多次）。
                # 前端不读它，忽略即可；trace 与将来的"按调用分组用量"靠它。
                event = events.emit("delta", content=delta, call_id=call_id)
                apply_event(state, event)
                yield event
            for tc in getattr(chunk, "tool_call_chunks", None) or []:
                index = tc.get("index")
                if index is None:
                    continue
                entry = tool_call_acc.setdefault((call_id, index), {"name": "", "args_str": "", "id": ""})
                if tc.get("name"):
                    entry["name"] = tc["name"]
                if tc.get("id"):
                    entry["id"] = tc["id"]
                    tool_call_by_id[tc["id"]] = (call_id, index)
                entry["args_str"] += tc.get("args") or ""
            for tc in getattr(chunk, "tool_calls", None) or []:
                tc_id = tc.get("id")
                if tc_id and tc_id not in tool_call_by_id and tc_id not in announced and (tc.get("args") or tc.get("name")):
                    announced.add(tc_id)
                    event = events.emit("tool_call", name=tc.get("name"), arguments=tc.get("args", {}), id=tc_id, state="running")
                    apply_event(state, event)
                    yield event
            um = getattr(chunk, "usage_metadata", None)
            if um:
                # 同一次调用内按最后一次为准（有的厂商在每个分块上给累计值），不同调用之间相加。
                # 用量变化时同时发一条 llm_usage 事件：事件流里有了它，重放才能还原每次调用的 token
                # （此前只在 state.usage_by_call 里，事件层看不到）。
                usage = {"prompt_tokens": um.get("input_tokens", 0), "completion_tokens": um.get("output_tokens", 0),
                         "total_tokens": um.get("total_tokens", 0)}
                if state.usage_by_call.get(call_id) != usage:
                    usage_event = events.emit("llm_usage", call_id=call_id, usage=usage)
                    apply_event(state, usage_event)
                    yield usage_event
            if tracer:
                tracer.on_chunk(call_id, delta, [tc.get("name") for tc in (getattr(chunk, "tool_call_chunks", None) or [])])
        elif isinstance(chunk, ToolMessage):
            if tracer and (step := tracer.close_call(state)):
                yield events.emit("trace", step=step)
            tc_id = chunk.tool_call_id
            key = tool_call_by_id.get(tc_id) if tc_id else None
            entry = tool_call_acc.get(key) if key is not None else None
            tool_name = "工具"
            args = {}
            if entry:
                tool_name = entry["name"] or "工具"
                if entry["args_str"]:
                    try:
                        args = json.loads(entry["args_str"])
                    except json.JSONDecodeError:
                        # 模型拼出的参数不是合法 JSON：原样透传给前端展示，不中断对话
                        logger.warning("工具调用参数不是合法 JSON run_id=%s tool=%s", run_id, entry["name"])
                        args = {"_raw": entry["args_str"]}
                call_id_for_event = tc_id or entry["id"]
                if call_id_for_event not in announced:
                    announced.add(call_id_for_event)
                    event = events.emit("tool_call", name=tool_name, arguments=args, id=call_id_for_event, state="running")
                    apply_event(state, event)
                    yield event
            # 下发（tool_result 事件与调用链）按 preview 截断；落库要留全貌供事后排查，按 STORE 截断，两者不共用一个值。
            # state 按三种终态之一：denied（闸门拒绝，见 _tool_result_state）/ error（LangChain 标了 error）/ done。
            raw_result = str(chunk.content)
            result = raw_result[:tool_result_chars]
            event = events.emit("tool_result", content=result, tool_call_id=tc_id,
                                state=_tool_result_state(result, getattr(chunk, "status", "success")))
            apply_event(state, event, stored_result=raw_result[:TOOL_RESULT_STORE_CHARS])
            yield event
            if tracer:
                yield events.emit("trace", step=tracer.tool_step(tool_name, args, result))
    run_cancel.raise_if_cancelled(run_id)  # 取消恰好落在最后一段之后：不要再把这一轮记成正常答完
    if tracer and (step := tracer.close_call(state)):
        yield events.emit("trace", step=step)


def _switch_info(ctx: chat_service.ChatContext) -> dict:
    """done 里的切换信息（docs/15 RS-03）：只有这一轮由备用模型回答时才有这两个键。"""
    if ctx.fallback_from_model_id is None:
        return {}
    return {"model_id": ctx.model.id, "fallback_from_model_id": ctx.fallback_from_model_id}


def _title_info(db, conversation_id: int, model_id: int, run_id: int, answer: str) -> dict:
    """done 里的 title_pending（docs/15 CH-20）：正在后台起标题时才有这个键，前端据此过几秒来取新标题。
    回答已经落库、运行记录已收尾，这一步出错只记日志，不能把答完的一轮改记成失败。"""
    try:
        return {"title_pending": True} if chat_extras.schedule_title(db, conversation_id, model_id, run_id, answer) else {}
    except Exception:
        db.rollback()
        logger.warning("安排自动标题失败 conversation_id=%s", conversation_id, exc_info=True)
        return {}


def _cancelled_event(events: EventStream, state: StreamState, user_message_id: int | None = None) -> dict:
    """运行记录页取消了这一轮（run_service.cancel_run）时告诉还连着的客户端。落库不在这里做：
    调用方保持 finished=False，由 finally 里的中断收尾补上已生成的部分，与使用者自己点停止走同一条路。"""
    event = events.emit("error", message=CANCELLED_MESSAGE, finished_reason="interrupted", message_id=None, user_message_id=user_message_id)
    apply_event(state, event)
    return event


async def stream_chat(turn: ChatTurn) -> AsyncGenerator[dict, None]:
    """执行一轮智能体对话并逐个产出事件。模型对话与工作流对话各走 stream_model / stream_workflow。

    客户端中断（停止按钮 / 断网）时生成器被关闭，finally 收尾：已生成的部分回答落库、运行记录置 cancelled，
    避免运行记录永远停在 running。自己开数据库会话，路由请求结束后它还在用。
    """
    db = SessionLocal()
    state = StreamState()
    events = EventStream(f"run-{turn.run_id}")
    finished = False  # 已正常收尾（done / failed）；finally 据此判断是否为客户端中断
    started = time.perf_counter()
    try:
        try:
            # 检索、历史装配要几百毫秒到几秒，放线程池，不拖住事件循环上的其他请求
            ctx = await run_in_threadpool(chat_service.build_chat_context, db, turn.agent_id, turn.message, turn.conversation_id,
                                          role=turn.role, agent_version=turn.agent_version, kb_scope=turn.kb_scope,
                                          allow_http_tools=turn.allow_http_tools, run_id=turn.run_id, source=turn.source)
        except Exception as e:
            if not isinstance(e, BizError):
                logger.exception("对话上下文构建失败 run_id=%s agent_id=%s", turn.run_id, turn.agent_id)
            failed_id = _fail_turn(db, turn.run_id, turn.conversation_id, state, e, citations=[], tool_calls=[])
            finished = failed_id is not None
            error = events.emit("error", message=public_error(e), finished_reason=_finished_reason(e),
                                message_id=failed_id, user_message_id=turn.user_message_id)
            apply_event(state, error)
            yield error
            return
        state.citations = ctx.citations
        # 来源 IP 在事件循环里取好再传进线程池，不依赖线程池是否复制请求上下文
        await run_in_threadpool(_audit_retrieval, db, turn, ctx, get_client_ip())
        # kb_unsearchable 是追加字段（docs/04 第 5 节只追加不改变既有字段）：本轮绑定了、但当前检索不了的库
        # （向量模型被停用/删除）。没有它，用户看到"回答里没引用"分不清是库里确实没内容还是库坏了。
        citations_event = events.emit("citations", citations=state.citations, kb_unsearchable=ctx.kb_unsearchable)
        apply_event(state, citations_event)
        yield citations_event
        try:
            # 下发给前端的工具结果长度走配置（默认 1000，docs/15 CH-12）；落库口径仍是 TOOL_RESULT_STORE_CHARS
            async for event in _agent_events(ctx, state, events, started, run_id=turn.run_id,
                                             tool_result_chars=settings.CHAT_TOOL_RESULT_MAX_CHARS, trace=False):
                yield event
            usage = state.usage()
            assistant_msg = await run_in_threadpool(chat_service.save_assistant_message, db, turn.conversation_id, state.content, state.citations,
                                                    usage, state.tool_calls, turn.run_id, reasoning=state.reasoning)
            # 首字耗时只在成功收尾时落库（docs/15 OP-07）：失败、取消、工作流运行保持 NULL。
            # 它是统计用的旁路数据：写不进去只记日志、回滚这一步，不能落进下面的 except 把已经答完的这一轮记成失败
            try:
                await run_in_threadpool(run_service.set_first_token_ms, db, turn.run_id, state.first_token_ms)
            except Exception:
                db.rollback()
                logger.warning("记录首字耗时失败 run_id=%s", turn.run_id, exc_info=True)
            await run_in_threadpool(chat_service.finalize_run, db, turn.run_id, "success", content=state.content, usage=usage)
            finished = True
            logger.info("对话完成 run_id=%s 首字节 %sms 总 %dms", turn.run_id, state.first_token_ms if state.first_token_ms is not None else "-", int((time.perf_counter() - started) * 1000))
            title_info = await run_in_threadpool(_title_info, db, turn.conversation_id, ctx.model.id, turn.run_id, state.content)
            done = events.emit("done", message_id=assistant_msg.id, run_id=turn.run_id, conversation_id=turn.conversation_id,
                               usage=usage, finished_reason="completed", user_message_id=turn.user_message_id, **_switch_info(ctx), **title_info)
            apply_event(state, done)
            yield done
            if ctx.summary_pending:
                # 摘要压缩是一次完整的模型调用，放到响应之后的后台线程，下一轮对话用到新摘要
                chat_service.schedule_summary_refresh(ctx.model.id, turn.conversation_id, ctx.history_limit)
        except run_cancel.RunCancelled:
            yield _cancelled_event(events, state, turn.user_message_id)
        except Exception as e:
            _log_failure(e, turn.run_id, f"agent={turn.agent_id}")
            failed_id = _fail_turn(db, turn.run_id, turn.conversation_id, state, e, citations=state.citations, tool_calls=state.tool_calls)
            finished = failed_id is not None
            error = events.emit("error", message=public_error(e), finished_reason=_finished_reason(e),
                                message_id=failed_id, user_message_id=turn.user_message_id)
            apply_event(state, error)
            yield error
    finally:
        if not finished:
            try:
                chat_service.finalize_cancelled_chat(db, turn.run_id, turn.conversation_id, state.content, state.citations, state.usage(),
                                                     state.tool_calls, reasoning=state.reasoning)
            except Exception:
                logger.exception("对话中断收尾失败 run_id=%s", turn.run_id)
        run_cancel.discard(turn.run_id)
        db.close()


@dataclass(frozen=True)
class ModelTurn:
    """模型对话一轮的执行参数（docs/17 §3.1）：只认模型，没有智能体、没有发布版本。"""

    model_id: int
    user_id: int
    message: str
    conversation_id: int
    run_id: int
    source: str = "chat"
    user_message_id: int | None = None


async def stream_model(turn: ModelTurn) -> AsyncGenerator[dict, None]:
    """执行一轮模型对话。与智能体对话共用 _agent_events（工具为空时它就是"调模型、流式吐字"），
    所以事件形状、落库、幂等回放、中断收尾全部一致，前端不需要为它做任何特判。

    客户端中断时与智能体对话同样收尾：已生成部分落库、运行记录置 cancelled。
    """
    from app.services import model_chat  # 局部导入：model_chat 依赖本模块的 ChatContext 装配路径

    db = SessionLocal()
    state = StreamState()
    events = EventStream(f"run-{turn.run_id}")
    finished = False
    started = time.perf_counter()
    try:
        try:
            ctx = await run_in_threadpool(model_chat.build_model_context, db, turn.model_id, turn.message, turn.conversation_id)
        except Exception as e:
            if not isinstance(e, BizError):
                logger.exception("模型对话上下文构建失败 run_id=%s model_id=%s", turn.run_id, turn.model_id)
            failed_id = _fail_turn(db, turn.run_id, turn.conversation_id, state, e, citations=[], tool_calls=[])
            finished = failed_id is not None
            error = events.emit("error", message=public_error(e), finished_reason=_finished_reason(e),
                                message_id=failed_id, user_message_id=turn.user_message_id)
            apply_event(state, error)
            yield error
            return
        # 模型对话不检索，citations 恒为空：照常发一帧，前端不必判断"有没有这一步"
        citations_event = events.emit("citations", citations=[])
        apply_event(state, citations_event)
        yield citations_event
        try:
            # 展示长度与智能体对话同一个配置（core/limits 的说明）：实时与历史一样长
            async for event in _agent_events(ctx, state, events, started, run_id=turn.run_id,
                                             tool_result_chars=settings.CHAT_TOOL_RESULT_MAX_CHARS, trace=False, source="model"):
                yield event
            usage = state.usage()
            # 思维链同智能体对话一起落库（2026-12-14 前模型对话没存，刷新后"思考过程"就没了；失败 / 停止两条收尾路径也存）
            assistant_msg = await run_in_threadpool(chat_service.save_assistant_message, db, turn.conversation_id, state.content, [],
                                                    usage, [], turn.run_id, reasoning=state.reasoning)
            await run_in_threadpool(chat_service.finalize_run, db, turn.run_id, "success", content=state.content, usage=usage)
            finished = True
            title_info = await run_in_threadpool(_title_info, db, turn.conversation_id, ctx.model.id, turn.run_id, state.content)
            done = events.emit("done", message_id=assistant_msg.id, run_id=turn.run_id, conversation_id=turn.conversation_id,
                               usage=usage, finished_reason="completed", user_message_id=turn.user_message_id, **title_info)
            apply_event(state, done)
            yield done
        except run_cancel.RunCancelled:
            yield _cancelled_event(events, state, turn.user_message_id)
        except Exception as e:
            _log_failure(e, turn.run_id, f"model={turn.model_id}")
            failed_id = _fail_turn(db, turn.run_id, turn.conversation_id, state, e, citations=[], tool_calls=[])
            finished = failed_id is not None
            error = events.emit("error", message=public_error(e), finished_reason=_finished_reason(e),
                                message_id=failed_id, user_message_id=turn.user_message_id)
            apply_event(state, error)
            yield error
    finally:
        if not finished:
            try:
                chat_service.finalize_cancelled_chat(db, turn.run_id, turn.conversation_id, state.content, [], state.usage(), [],
                                                     reasoning=state.reasoning)
            except Exception:
                logger.exception("模型对话中断收尾失败 run_id=%s", turn.run_id)
        run_cancel.discard(turn.run_id)
        db.close()


@dataclass(frozen=True)
class WorkflowTurn:
    """工作流对话一轮的执行参数（docs/17 §3.4 方案 c）：每轮一次独立运行，会话只做历史展示。"""

    workflow_id: int
    user_id: int
    role: str | None  # 知识库检索节点按它判可见性（与 POST /run 同口径）
    message: str
    conversation_id: int
    run_id: int
    inputs: dict  # 消息已按声明填进对应变量，其余变量取默认值（workflow_chat.build_inputs）
    # 这一轮要执行的线上版本号（FR-075）：准备阶段就定好并写进 runs.workflow_version，
    # 按它取快照执行 —— 与运行记录上的版本号必须是同一个，中途发布不会让两者对不上
    version: int
    user_message_id: int | None = None


async def stream_workflow(turn: WorkflowTurn) -> AsyncGenerator[dict, None]:
    """执行一轮工作流对话，把节点进度映射成对话事件（docs/17 §3.5）。

    用 graph.astream(stream_mode="updates") 拿"每个节点完成时的增量"，不为进度去改引擎：
    引擎的节点工厂一个都不用动，工作流本身的执行语义保持原样（这是它比"给引擎加进度钩子"更划算的地方）。
    每完成一个节点就发一对 tool_call + tool_result —— 复用现有工具卡片 UI，前端不新增事件类型。
    代价是节点卡片出现时已是完成态、看不到转圈；换来的是引擎零改动、事件契约不扩。

    首版不做对话内审批（docs/17 §3.6）：遇到人工审核节点按"已暂停"收尾，
    回答里给出去运行详情页审批的指引，resume 仍在运行记录页完成。

    检查点清理（docs/15 WF-12）：thread_id 就是 turn.run_id，**三个终态（success / failed / cancelled）
    各清一次**，与 workflow_service.execute_workflow 同一口径；awaiting_review 分支绝不清理 ——
    那一轮的检查点是运行记录页审批后 resume 的唯一依据，清掉之后审批一提交就会从空 state 重跑。
    清理走 delete_thread_safely（失败只记日志）：对话流里抛出收尾错误会直接变成用户看到的事件错误，
    拿"回收失败"污染"这轮对话的结果"是不可接受的。
    """
    from app.services import workflow_chat  # 局部导入：workflow_chat 依赖会话与 io_contract，避免顶层循环
    from app.workflow.engine import WorkflowState, build_workflow

    db = SessionLocal()
    state = StreamState()
    events = EventStream(f"run-{turn.run_id}")
    finished = False
    started = time.perf_counter()
    try:
        citations_event = events.emit("citations", citations=[])  # 工作流可能检索，但引用不出现在对话里
        apply_event(state, citations_event)
        yield citations_event
        try:
            # 读线上发布的快照（不是草稿），版本号取这一轮运行记录上记的那个
            workflow = await run_in_threadpool(workflow_chat.load_workflow, db, turn.workflow_id, turn.version)
            # initial_state 按 io_contract 造出首跑 state，这里收窄成图声明的 WorkflowState 交给 astream
            initial = WorkflowState(**await run_in_threadpool(workflow_chat.initial_state, workflow.graph, turn.inputs))
            graph = build_workflow(workflow.graph, run_id=turn.run_id, role=turn.role)
            # thread_id 固定用 run_id：图编译时绑了 checkpointer，不传会直接抛错
            config: RunnableConfig = {"configurable": {"thread_id": str(turn.run_id)}}
            # 节点输出按完成顺序收集，最后一个非空的转成回答；__interrupt__ 说明停在人工审核节点
            outputs: list = []
            interrupted = False
            # 事件 id 用独立计数器，不能拿 outputs 的长度：循环节点会跑多次、且不是每个节点都写 output，
            # 用长度会让两个节点撞同一个 id，前端把两次执行合并成一张卡片（apply_event 按 id 去重）
            seq_no = 0
            async for update in graph.astream(initial, config=config, stream_mode="updates"):
                for node_id, node_output in (update or {}).items():
                    if node_id == "__interrupt__":
                        interrupted = True
                        continue
                    step = workflow_chat.node_step(workflow.graph, node_id, node_output)
                    call_id = f"{node_id}-{seq_no}"
                    seq_no += 1
                    call_event = events.emit("tool_call", name=step["label"], arguments={"节点": node_id}, id=call_id, state="running")
                    apply_event(state, call_event)
                    yield call_event
                    result_event = events.emit("tool_result", content=step["preview"], tool_call_id=call_id, state=step["status"])
                    apply_event(state, result_event, stored_result=step["preview"])
                    yield result_event
                    if isinstance(node_output, dict) and "output" in node_output:
                        outputs.append(node_output["output"])
            run_cancel.raise_if_cancelled(turn.run_id)  # 取消落在最后一个节点执行期间：引擎的节点检查点已经过了，在这里补判一次
            answer = workflow_chat.answer_of(outputs, interrupted)
            if answer:
                delta = events.emit("delta", content=answer)
                apply_event(state, delta)
                yield delta
            usage = state.usage()
            assistant_msg = await run_in_threadpool(chat_service.save_assistant_message, db, turn.conversation_id, state.content, [],
                                                    usage, state.tool_calls, turn.run_id)
            if interrupted:
                # 等待人工审核不是终态（与 POST /run 同一口径）：不写 finished_at，运行记录留在 awaiting_review，
                # 审批走运行记录页的 resume，审批完由那条路径收尾。这里写 success 会让它再也 resume 不了。
                await run_in_threadpool(workflow_chat.mark_awaiting_review, db, turn.run_id, state.content, outputs)
                finished = True
                done = events.emit("done", message_id=assistant_msg.id, run_id=turn.run_id, conversation_id=turn.conversation_id,
                                   usage=usage, finished_reason="interrupted", user_message_id=turn.user_message_id)
                apply_event(state, done)
                yield done
                return
            await run_in_threadpool(chat_service.finalize_run, db, turn.run_id, "success", content=state.content, usage=usage)
            delete_thread_safely(str(turn.run_id))
            finished = True
            done = events.emit("done", message_id=assistant_msg.id, run_id=turn.run_id, conversation_id=turn.conversation_id,
                               usage=usage, finished_reason="completed", user_message_id=turn.user_message_id)
            apply_event(state, done)
            yield done
        except Exception as e:
            # RunCancelled 在节点里抛出后可能被图框架包装成别的异常，按标记判断而不是按类型（与 execute_workflow 同一口径）
            if run_cancel.is_cancelled(turn.run_id):
                yield _cancelled_event(events, state, turn.user_message_id)
                return
            _log_failure(e, turn.run_id, f"workflow={turn.workflow_id}")
            failed_id = _fail_turn(db, turn.run_id, turn.conversation_id, state, e, citations=[], tool_calls=state.tool_calls)
            finished = failed_id is not None
            if finished:
                delete_thread_safely(str(turn.run_id))  # 没收成尾时由 finally 按中断收尾，并在那里清检查点
            error = events.emit("error", message=public_error(e), finished_reason=_finished_reason(e),
                                message_id=failed_id, user_message_id=turn.user_message_id)
            apply_event(state, error)
            yield error
    finally:
        if not finished:
            try:
                chat_service.finalize_cancelled_chat(db, turn.run_id, turn.conversation_id, state.content, [], state.usage(), state.tool_calls,
                                                     reasoning=state.reasoning)
            except Exception:
                logger.exception("工作流对话中断收尾失败 run_id=%s", turn.run_id)
            # 客户端断开 / 生成器被关闭：这一轮同样是终态（cancelled），检查点要清。
            # 放在 finished 判定之内：awaiting_review 那条路径已置 finished=True 后 return，走不到这里。
            delete_thread_safely(str(turn.run_id))
        run_cancel.discard(turn.run_id)
        db.close()


async def replay_chat(replay: chat_service.ReplayChat) -> AsyncGenerator[dict, None]:
    """幂等回放（docs/15 3.7.1）：同一会话里重复的 client_message_id 不落消息、不调模型，按首次的结果下发同样的事件形状——
    首次完成：citations（有的话）+ 一条 delta 带回答全文 + done（首次的 message_id / run_id，replayed=true）；
    首次失败或中断：一条 error 带首次的错误文案。首次仍在生成的在 prepare_chat 就 409 了，到不了这里。"""
    if replay.status != "success":
        yield {"type": "error", "message": replay.error, "user_message_id": replay.user_message_id,
               "finished_reason": "interrupted" if replay.status == "cancelled" else "error"}
        return
    if replay.citations:
        yield {"type": "citations", "citations": replay.citations}
    yield {"type": "delta", "content": replay.content}
    yield {"type": "done", "message_id": replay.message_id, "run_id": replay.run_id, "conversation_id": replay.conversation_id,
           "usage": replay.usage, "replayed": True, "finished_reason": "completed", "user_message_id": replay.user_message_id}


def _log_failure(e: Exception, run_id: int, owner: str) -> None:
    """失败日志。owner 是"这轮属于谁"的可读描述（agent=3 / model=2 / workflow=5），
    三种对话共用，避免为每条路径各写一份日志格式。"""
    if isinstance(e, (BizError, ToolRoundsExceeded)):
        logger.warning("对话以业务错误结束 run_id=%s %s：%s", run_id, owner, e)
    else:
        logger.exception("对话生成失败 run_id=%s %s", run_id, owner)


async def stream_debug(turn: chat_service.DebugTurn) -> AsyncIterator[dict]:
    """装配页调试（docs/15 3.4，FR-041）：与线上同一个模型与工具循环，多下发实际系统提示词（prompt）与调用链（trace），
    done 带首字 / 总耗时 / 检索耗时 / 成本。不建会话、不落消息；运行记录 source=debug，中断时置 cancelled。"""
    db = SessionLocal()
    state = StreamState()
    events = EventStream(f"run-{turn.run_id}")
    finished = False
    started = time.perf_counter()
    try:
        try:
            ctx = await run_in_threadpool(chat_service.build_debug_context, db, turn)
            await run_in_threadpool(_audit_retrieval, db, turn, ctx, get_client_ip(), "debug")
            state.citations = ctx.citations
            yield events.emit("prompt", system_prompt=ctx.system_prompt[:PROMPT_EVENT_MAX_CHARS], history_count=len(ctx.history_messages) - 1)
            # 与线上对话同一口径（追加字段）：调试面板也要能看出"这个库检索不了"，否则调试时同样是静默的
            yield events.emit("citations", citations=state.citations, kb_unsearchable=ctx.kb_unsearchable)
            for step in ctx.trace:
                yield events.emit("trace", step=step)
            async for event in _agent_events(ctx, state, events, started, run_id=turn.run_id,
                                             tool_result_chars=DEBUG_TOOL_RESULT_CHARS, trace=True, source="debug"):
                yield event
        except run_cancel.RunCancelled:
            yield _cancelled_event(events, state)
            return
        except Exception as e:
            _log_failure(e, turn.run_id, f"agent={turn.agent_id}")
            chat_service.finalize_run(db, turn.run_id, "failed", content=state.content or None, usage=state.usage() or None,
                                      error=e.detail if isinstance(e, BizError) else str(e))
            finished = True
            error = events.emit("error", message=public_error(e), finished_reason=_finished_reason(e))
            apply_event(state, error)
            yield error
            return
        usage = state.usage()
        await run_in_threadpool(chat_service.finalize_run, db, turn.run_id, "success", content=state.content, usage=usage)
        finished = True
        run = db.get(Run, turn.run_id)
        metrics = {"first_token_ms": state.first_token_ms, "latency_ms": int((time.perf_counter() - started) * 1000), "retrieval_ms": ctx.retrieval_ms,
                   "cost": run.cost if run else None, "model_id": ctx.model.id, "model_name": ctx.model.name, "config_source": turn.config_source}
        done = events.emit("done", run_id=turn.run_id, usage=usage, metrics=metrics, finished_reason="completed", **_switch_info(ctx))
        apply_event(state, done)
        yield done
    finally:
        if not finished:
            try:
                chat_service.finalize_run(db, turn.run_id, "cancelled", content=state.content, usage=state.usage() or None)
            except Exception:
                logger.exception("调试中断收尾失败 run_id=%s", turn.run_id)
        run_cancel.discard(turn.run_id)
        db.close()
