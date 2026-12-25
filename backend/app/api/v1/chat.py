"""智能体对话路由：以 SSE 流式返回模型生成内容、工具调用过程与运行结果。

对话接口需要登录鉴权（JWT 或 API Key），鉴权来源由 get_current_user 统一处理；装配页调试接口只给 admin / developer 的 JWT。
这里只做三件事：入参校验、建会话与运行记录（错误以 HTTP 状态码返回），以及把执行器的事件转成 SSE 帧；
流式执行在 services/chat_runner（2026-09-25 从本文件下沉，调试、分享访客也要复用它）。
"""

import asyncio
import json
from contextlib import aclosing
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import AfterValidator, BaseModel, Field, field_validator, model_validator
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.config import settings
from app.core.deps import current_api_key, get_current_user, require_roles
from app.core.exceptions import BizError
from app.core.upload import spool_upload
from app.db.models import User
from app.db.session import get_db
from app.schemas import CALLER_ID_PATTERN, AgentIn
from app.services import chat_attachment_service, chat_events, chat_runner, chat_service, conversation_service
from app.services import model_chat as model_chat_service
from app.services import workflow_chat as workflow_chat_service

router = APIRouter(tags=["chat"])


class TurnIn(BaseModel):
    """一轮对话的公共请求体（登录对话 ChatIn 与分享访客 GuestChatIn 共用，校验口径只有这一处）。

    message 为用户消息（1～CHAT_MESSAGE_MAX_CHARS 字符，全是空白由服务层返回 400）；conversation_id 为空表示开启新对话。
    client_message_id：幂等键，续聊时重复提交同一个不会重复落消息、重复调模型，而是回放首次的结果（docs/15 3.7.1），
    1～64 字、只能是字母数字与 ._:@-（422）。
    regenerate / edit_message_id（docs/15 CH-06，2026-12-14 起，只对智能体对话与模型对话生效）：
    - regenerate=true：重新生成最后一轮，不新增用户消息，最后一条用户消息之后的回答打失效标记后重答；
      message 须与会话里最后一条有效用户消息一致（不一致 409，说明前端不是最新状态）。
    - edit_message_id：编辑这条用户消息后重答，它和之后的消息打失效标记，message 是编辑后的新问题。
    两者互斥、都必须带 conversation_id、都不能带 client_message_id（幂等键约束的是"新落的用户消息"，与这两种操作语义不清），违者 422。
    """

    message: str = Field(min_length=1, max_length=settings.CHAT_MESSAGE_MAX_CHARS)
    conversation_id: int | None = None
    client_message_id: str | None = Field(None, pattern=CALLER_ID_PATTERN)
    regenerate: bool = False
    edit_message_id: int | None = Field(None, ge=1)

    @model_validator(mode="after")
    def _check_turn_control(self):
        if self.regenerate and self.edit_message_id is not None:
            raise ValueError("regenerate 与 edit_message_id 不能同时使用")
        action = "重新生成" if self.regenerate else ("编辑重答" if self.edit_message_id is not None else None)
        if action and self.conversation_id is None:
            raise ValueError(f"{action}必须带 conversation_id")
        if action and self.client_message_id is not None:
            raise ValueError(f"{action}不能同时带 client_message_id")
        return self


class ChatIn(TurnIn):
    """登录 / API Key 对话请求体：在 TurnIn 之上多 end_user 与 response_mode。
    end_user：API Key 背后的终端用户（只对 Key 生效，登录请求带了 400），同一个 Key 下不同终端用户的会话互不可见；
    1～64 字、只能是字母数字与 ._:@-（422）。"""

    end_user: str | None = Field(None, pattern=CALLER_ID_PATTERN)
    # 随这条消息发送的附件（docs/15 CH-13）：先 POST /chat/attachments 拿到 id，再带在这里；只有智能体对话支持
    attachment_ids: list[int] = Field(default_factory=list, max_length=chat_attachment_service.MAX_PER_MESSAGE)
    # 响应模式（docs/15 PB-10，与工作流对外接口 WF-05 同一个词）：
    # streaming = 现在的 SSE 事件流（默认，所有既有调用方不受影响）；
    # blocking  = 服务端跑完一整轮后返回一个 JSON，字段与流式 done 事件对齐，对接方不必解析 SSE。
    response_mode: Literal["streaming", "blocking"] = "streaming"

    @field_validator("attachment_ids")
    @classmethod
    def _dedupe_attachments(cls, value: list[int]) -> list[int]:
        return list(dict.fromkeys(value))

    @model_validator(mode="after")
    def _check_attachments(self):
        if self.attachment_ids and (self.regenerate or self.edit_message_id is not None):
            raise ValueError("重新生成与编辑重答沿用原问题的附件，不能再带 attachment_ids")
        return self


def _reject_attachments(data: ChatIn, target: str) -> None:
    """模型对话与工作流对话没有"是否允许上传"的配置，附件只在智能体对话里生效；带了就明确拒绝，不能悄悄忽略。"""
    if data.attachment_ids:
        raise BizError(400, f"{target}不支持附件，请在开启了文件上传的智能体里使用")


# 调试历史由前端保存并随请求带上（docs/15 3.4）：条数与总长都要有界，否则一次请求就能塞进任意大的上下文
DEBUG_HISTORY_MAX_ITEMS = 40
DEBUG_HISTORY_MAX_CHARS = 64000


class DebugHistoryItem(BaseModel):
    role: Literal["user", "assistant"]
    content: str


def _check_history_chars(value: list[DebugHistoryItem]) -> list[DebugHistoryItem]:
    if sum(len(h.content) for h in value) > DEBUG_HISTORY_MAX_CHARS:
        raise ValueError(f"调试历史总长不能超过 {DEBUG_HISTORY_MAX_CHARS} 字")
    return value


# 装配页调试与提示词调试台（prompt_templates.py）共用的历史字段：条数与总长的上限只写在这里
DebugHistory = Annotated[list[DebugHistoryItem], Field(max_length=DEBUG_HISTORY_MAX_ITEMS), AfterValidator(_check_history_chars)]


class DebugChatIn(BaseModel):
    """装配页调试请求体。config_source：inline 用请求里的 config（编辑器当前内容，含未保存修改）、draft 用已保存的草稿、
    live 用线上版本；只有 inline 带 config，其余带了 422。config 结构同 PUT /agents/{id}（不含 expected_updated_at）。"""

    message: str = Field(min_length=1, max_length=settings.CHAT_MESSAGE_MAX_CHARS)
    history: DebugHistory = Field(default_factory=list)
    config_source: Literal["inline", "draft", "live"] = "inline"
    config: AgentIn | None = None

    @model_validator(mode="after")
    def _check(self):
        if self.config_source == "inline" and self.config is None:
            raise ValueError("config_source 为 inline 时必须带 config")
        if self.config_source != "inline" and self.config is not None:
            raise ValueError("只有 config_source 为 inline 时才能带 config")
        return self


# SSE 心跳：事件之间的静默期超过这么多秒就发一行注释帧。
# 模型首字节慢、工具执行久、上游半开连接时，客户端长时间收不到任何字节，
# 浏览器与中间代理会以为连接死了，前端也只能一直显示"正在思考"。
SSE_HEARTBEAT_SECONDS = 15


def _sse(data: dict) -> str:
    """把数据包装成 SSE 的 data 帧（UTF-8，JSON 序列化）。

    刻意不加 SSE 的 `id:` 行：前端用 fetch 手工解析（不是 EventSource），浏览器不会拿 id 做
    Last-Event-ID 重连；而现有解析按整块 `startsWith("data: ")` 判断事件，多一行 `id:` 会让
    整块被丢掉。seq / reply_id 放在事件体内（docs/16 P0），将来做续传按它们重放，不改帧格式。
    """
    return "data: " + json.dumps(data, ensure_ascii=False) + "\n\n"


async def sse_stream(events):
    """执行器事件 → SSE 帧；事件之间空闲超过 SSE_HEARTBEAT_SECONDS 时插入心跳注释帧。

    客户端断开时显式关闭执行器，让它的 finally 立刻收尾（部分回答落库、运行记录置 cancelled），
    而不是等垃圾回收时才关。分享访客路由（public_shares）也用它。

    心跳用 SSE 规范的注释行（以 `:` 开头）：符合规范的客户端天然忽略，
    本项目的解析器只认 `data: ` 前缀，注释行被跳过，前端解析不用改。
    它的作用是让连接在长静默期里不被中间设备掐断，也给前端一个"还活着"的依据。
    """
    async with aclosing(events) as it:
        # 心跳不能直接用 asyncio.wait_for 包 __anext__()：wait_for 超时会 cancel 那个任务，
        # 而取消 __anext__ 会把生成器关掉，之后永远取不到下一个事件——done 帧就此丢失。
        # 正确做法是把 __anext__ 起成独立 Task，超时只放弃等待、不取消它，下一轮接着等同一个 Task。
        pending: asyncio.Task | None = None
        try:
            while True:
                if pending is None:
                    pending = asyncio.ensure_future(it.__anext__())
                # 先取成局部变量再断言：pending 声明为 Optional，上面那次赋值不给检查器留下"走到这里必定有值"的推理，
                # 而塞进 wait 的集合与后面的 .result() 都要求是确定的 Task。
                task = pending
                assert task is not None
                done, _ = await asyncio.wait({task}, timeout=SSE_HEARTBEAT_SECONDS)
                if not done:
                    # 只是慢，不是结束：发心跳，继续等同一个 Task
                    yield ": ping\n\n"
                    continue
                try:
                    event = task.result()
                except StopAsyncIteration:
                    break
                pending = None
                yield _sse(event)
        finally:
            # 客户端断开或异常退出时把未完成的 Task 收掉，不让它挂着
            if pending is not None and not pending.done():
                pending.cancel()


# 一轮对话的定位信息放进响应头（docs/15 CH-06，2026-12-14 起）：建流时就已确定，客户端在第一个事件之前就能拿到。
# 只放在 done / error 里不够——使用者中途点"停止"时客户端主动断开，收不到这两个事件，首轮新建的会话 id 与
# 这一轮问题的 id 都会丢，"停止后重新生成 / 编辑这句"就无从下手。
CONVERSATION_ID_HEADER = "X-Conversation-Id"
USER_MESSAGE_ID_HEADER = "X-User-Message-Id"


def turn_headers(conversation_id: int, user_message_id: int | None) -> dict[str, str]:
    headers = {CONVERSATION_ID_HEADER: str(conversation_id)}
    if user_message_id is not None:
        headers[USER_MESSAGE_ID_HEADER] = str(user_message_id)
    return headers


def _sse_response(events, conversation_id: int, user_message_id: int | None) -> StreamingResponse:
    """对话的 SSE 响应：事件流 + 一轮的定位响应头（turn_headers）。"""
    return StreamingResponse(sse_stream(events), media_type="text/event-stream",
                             headers=turn_headers(conversation_id, user_message_id))


class _BlockingFailed(Exception):
    """内部信号：执行器已经发过 error 事件（并完成收尾），把事件里的状态码与文案带回路由层。

    不直接抛原始异常：error 事件里的文案已经过 public_error 脱敏（原文可能含内部地址或上游整页 HTML），
    重新抛原异常等于绕过脱敏。
    """

    def __init__(self, event: dict, status: int):
        super().__init__(event.get("message") or "生成失败")
        self.event = event
        self.status = status


async def _blocking(events) -> dict:
    """blocking 模式的路由入口：把执行器事件收成 JSON，失败按 HTTP 状态码返回（docs/15 PB-10）。"""
    try:
        return await blocking_response(events, timeout=settings.CHAT_BLOCKING_TIMEOUT_SECONDS)
    except _BlockingFailed as e:
        raise BizError(e.status, e.event.get("message") or "生成失败")


async def blocking_response(events, *, timeout: float) -> dict:
    """把执行器的事件流收成一个 JSON（docs/15 PB-10 的 blocking 模式）。

    复用执行器，不重写执行逻辑：工具轮数上限、错误脱敏、检索、落库、中断收尾全部由
    chat_runner 的三个 stream_* 负责，这里只做"收齐 + 汇总 + 异常转状态码"。

    **超时后必须显式关闭生成器**（aclosing）：关掉才会走到执行器的 finally，
    把已生成的内容落库、运行记录置 cancelled。只放弃等待而不关闭，运行记录会永远停在 running。
    """
    collected: list[dict] = []
    async with aclosing(events) as it:
        try:
            async with asyncio.timeout(timeout):
                async for event in it:
                    collected.append(event)
                    if event.get("type") == "error":
                        # 执行器已经收尾（finalize_run failed），这里只需要把状态码给调用方。
                        # 流式事件里没有异常类型，只能按 finished_reason 与文案粗分：
                        # 轮数超限是 400，其余按 502（上游/执行故障）。业务 4xx 在更早的阶段
                        # 就已按 HTTP 状态码拒绝，不会走到这里。
                        status = 400 if event.get("finished_reason") == "exceed_max_iters" else 502
                        raise _BlockingFailed(event, status)
        except TimeoutError:
            # 超时：让 aclosing 关闭生成器，执行器按"客户端中断"收尾（内容落库、运行 cancelled）
            raise BizError(504, f"生成超时（{int(timeout)} 秒），已中止本轮；已生成的内容已保存，可稍后在会话里查看")
    done = next((e for e in reversed(collected) if e.get("type") == "done"), None)
    reduced = chat_events.reduce_events(collected)
    return {
        "conversation_id": done.get("conversation_id") if done else None,
        "message_id": done.get("message_id") if done else None,
        "user_message_id": done.get("user_message_id") if done else None,
        "run_id": done.get("run_id") if done else None,
        "content": reduced["content"],
        "citations": reduced["citations"],
        "tool_calls": reduced["tool_calls"],
        "usage": reduced["usage"],
        "status": "success" if done else "failed",
    }


# 附件接口只给登录用户（docs/15 CH-13）：三个角色都能用，但不放行 API Key —— 一个 Key 背后是对接方的很多终端用户，共用同一个账号
_login_user = require_roles("admin", "developer", "caller")


@router.get("/chat/attachments/policy")
def attachment_policy(user: User = Depends(_login_user)):
    """附件上传约束：{extensions, max_mb, max_chars, max_count}。前端据此设置文件选择框与大小预检。"""
    return chat_attachment_service.policy()


@router.post("/chat/attachments")
async def upload_attachment(agent_id: int = Form(..., description="要对话的智能体，须已开启文件上传"), file: UploadFile = File(...),
                            db: Session = Depends(get_db), user: User = Depends(_login_user)):
    """上传一个对话附件，当场解析成文本（docs/04 4.5）。返回 {id, name, file_type, size_bytes, char_count, truncated}。

    拿到的 id 在发送消息时放进 attachment_ids；一直没发送的 24 小时后自动删除。只存解析出的文本，不存原文件。
    智能体没开文件上传、类型不支持、内容与扩展名不符、有密码、读不出文字都是 400；超过大小 413；没发送的攒得太多 409。
    """
    user_id = user.id
    name, ext = await run_in_threadpool(chat_attachment_service.check_upload, db, user, agent_id, file.filename, file.size)
    path = await run_in_threadpool(spool_upload, file, settings.CHAT_ATTACHMENT_MAX_MB * 1024 * 1024,
                                   prefix="chat-attachment-", too_large=chat_attachment_service.too_large())
    return await run_in_threadpool(chat_attachment_service.create_from_path, db, user_id, name, ext, path)


@router.delete("/chat/attachments/{attachment_id}")
def delete_attachment(attachment_id: int, db: Session = Depends(get_db), user: User = Depends(_login_user)):
    """移除自己上传了还没发送的附件；别人的、已随消息发送的 404（已发送的随会话删除）。"""
    chat_attachment_service.delete_pending(db, user, attachment_id)
    return {"ok": True}


@router.post("/agents/{agent_id}/chat")
async def chat(agent_id: int, data: ChatIn, request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """发起对话。

    返回 SSE 事件流，事件类型包括 citations / delta / tool_call / tool_result / done / error（docs/04 第 5 节）。
    空消息、智能体不存在或未发布、会话不属于本人或不属于该智能体，都在建流之前以 HTTP 状态码拒绝，不写任何数据。
    """
    api_key = current_api_key(request)
    # Key 对话的检索范围（docs/15 3.7.1）；在 prepare_chat 提交之前取，提交后 ORM 对象过期、再读会多一次查询
    kb_scope = list(api_key.kb_ids or []) if api_key else None
    caller = conversation_service.caller_for(user, api_key, data.end_user)  # 登录请求带 end_user 在这里 400
    # 同步的库操作放线程池，不阻塞事件循环
    prepared = await run_in_threadpool(chat_service.prepare_chat, db, caller, agent_id, data.message, data.conversation_id,
                                       data.client_message_id, api_key, data.regenerate, data.edit_message_id, data.attachment_ids)
    if isinstance(prepared, chat_service.ReplayChat):  # 重复的 client_message_id：回放首次的结果
        if data.response_mode == "blocking":
            return await _blocking(chat_runner.replay_chat(prepared))
        return _sse_response(chat_runner.replay_chat(prepared), prepared.conversation_id, prepared.user_message_id)
    # 智能体对话跑的必定是某个发布版本（prepare_chat 已断言过一次），这里再断言是把"非 None"带给检查器；
    # 属性访问的收窄在不同检查器下不稳定，先取成局部变量。
    agent_version = prepared.agent_version
    assert agent_version is not None
    # message 取 prepared 的：重新生成时它是会话里的原问题（以库为准），正常一轮就是请求里的消息
    turn = chat_runner.ChatTurn(agent_id=agent_id, user_id=user.id, role=user.role, message=prepared.message,
                                conversation_id=prepared.conversation_id, run_id=prepared.run_id, agent_version=agent_version,
                                kb_scope=kb_scope, source=conversation_service.RUN_SOURCE_OF[caller.channel],
                                user_message_id=prepared.user_message_id)
    if data.response_mode == "blocking":
        return await _blocking(chat_runner.stream_chat(turn))
    return _sse_response(chat_runner.stream_chat(turn), prepared.conversation_id, prepared.user_message_id)


@router.post("/models/{model_id}/chat")
async def model_chat(model_id: int, data: ChatIn, request: Request, db: Session = Depends(get_db),
                     user: User = Depends(require_roles("admin", "developer"))):
    """模型对话（docs/17 §3.1）：直接和某个模型聊，不挂工具、不检索知识库、不经过智能体。

    只对 admin / developer 开放，且只认 JWT（API Key 403）：这是平台内的"试模型"入口，不是对外能力。
    caller 角色只看到智能体对话（docs/17 §3.7），所以这里不用 allow_api_key。
    拒绝（空消息、模型不存在或已停用、会话不属于该模型）都在建流之前以 HTTP 状态码返回。
    """
    _reject_attachments(data, "模型对话")
    caller = conversation_service.caller_for(user, None, data.end_user)
    prepared, replay = await run_in_threadpool(model_chat_service.prepare_model_chat, db, caller, model_id, data.message,
                                               data.conversation_id, data.client_message_id, data.regenerate, data.edit_message_id)
    if replay is not None:  # 重复的 client_message_id：回放首次的结果
        if data.response_mode == "blocking":
            return await _blocking(chat_runner.replay_chat(replay))
        return _sse_response(chat_runner.replay_chat(replay), replay.conversation_id, replay.user_message_id)
    # open_turn 的返回是"二选一"：(PreparedTurn, None) 或 (None, ReplayChat)，回放已经在上一条分支返回，
    # 这条分支里 prepared 必定有值；检查器推不出这个关系，断言一次。
    assert prepared is not None
    # message 取 prepared 的：重新生成时它是会话里的原问题（以库为准）
    turn = chat_runner.ModelTurn(model_id=model_id, user_id=user.id, message=prepared.message,
                                 conversation_id=prepared.conversation_id, run_id=prepared.run_id,
                                 source=conversation_service.RUN_SOURCE_OF[caller.channel], user_message_id=prepared.user_message_id)
    if data.response_mode == "blocking":
        return await _blocking(chat_runner.stream_model(turn))
    return _sse_response(chat_runner.stream_model(turn), prepared.conversation_id, prepared.user_message_id)


@router.post("/workflows/{workflow_id}/chat")
async def workflow_chat(workflow_id: int, data: ChatIn, request: Request, db: Session = Depends(get_db),
                        user: User = Depends(require_roles("admin", "developer"))):
    """工作流对话（docs/17 §3.4 方案 c）：一句话触发一次工作流运行，会话只做历史展示。

    只对 admin / developer 开放、只认 JWT（工作流的增删改查本来就只给这两个角色）。
    事件形状与智能体对话完全一致：节点进度走 tool_call / tool_result，最终输出走 delta。
    工作流没有可用作文本输入的变量、或还有必填变量没默认值时 400，且不建会话与运行记录。
    不支持重新生成与编辑重答（regenerate=true 或带 edit_message_id 时 400）：每一轮都是一次独立的工作流运行，重跑就是再发一次。
    """
    if data.regenerate or data.edit_message_id is not None:
        raise BizError(400, "工作流对话不支持重新生成与编辑，请直接再发一次")
    _reject_attachments(data, "工作流对话")
    caller = conversation_service.caller_for(user, None, data.end_user)
    prepared, replay = await run_in_threadpool(workflow_chat_service.prepare_workflow_chat, db, caller, workflow_id,
                                               data.message, data.conversation_id, data.client_message_id)
    if replay is not None:
        if data.response_mode == "blocking":
            return await _blocking(chat_runner.replay_chat(replay))
        return _sse_response(chat_runner.replay_chat(replay), replay.conversation_id, replay.user_message_id)
    # 同上：回放这条分支已经返回，走到这里的 prepared 必定有值。
    assert prepared is not None
    # 执行参数由 prepare_workflow_chat 一次算好放在 extra 里（run 记录的 input_data 也是同一份 inputs），
    # 这里只取出来用，不再重算；它在 prepare_workflow_chat 里必然是 {"inputs": ..., "version": ...}。
    # version 是准备阶段定下的线上版本号，已写进 runs.workflow_version，执行时按同一个版本取图（FR-075）。
    extra = prepared.extra
    assert extra is not None
    turn = chat_runner.WorkflowTurn(workflow_id=workflow_id, user_id=user.id, role=user.role, message=data.message,
                                    conversation_id=prepared.conversation_id, run_id=prepared.run_id,
                                    inputs=extra["inputs"], version=extra["version"], user_message_id=prepared.user_message_id)
    if data.response_mode == "blocking":
        return await _blocking(chat_runner.stream_workflow(turn))
    return _sse_response(chat_runner.stream_workflow(turn), prepared.conversation_id, prepared.user_message_id)


@router.post("/agents/{agent_id}/debug-chat")
async def debug_chat(agent_id: int, data: DebugChatIn, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """装配页当场调试（docs/15 3.4，FR-041；admin / developer，只认 JWT，API Key 403）。

    草稿与未保存的配置也能对话；事件在线上 6 类之外多出 prompt（实际系统提示词）与 trace（调用链步骤），
    done 不带会话与消息 ID、多带 metrics。运行记录 source=debug，不建会话、不落消息，运营指标不计。
    配置校验不过（与保存同一口径）等拒绝都在建流之前以 HTTP 状态码返回，不建运行记录。
    """
    turn = await run_in_threadpool(chat_service.prepare_debug, db, user, agent_id, data.message,
                                   [h.model_dump() for h in data.history], data.config_source, data.config)
    return StreamingResponse(sse_stream(chat_runner.stream_debug(turn)), media_type="text/event-stream")
