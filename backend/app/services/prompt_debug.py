"""提示词调试台（docs/15 RS-12，FR-091）：拿还没保存的提示词真的问一次指定的模型。

一次请求只问一个模型；页面上并排比较几个模型就是同时发几个请求，互不影响，一个失败不拖累其他。
与装配页调试（chat_runner.stream_debug）的区别：没有智能体，也就没有工具、知识库和运行记录，只进模型调用日志（D-05）。
不切备用模型：这里比的就是"这个模型怎么答"，换一个答就失去意义了（与模型对话同一口径）。
"""
import logging
import time
import uuid
from collections.abc import AsyncIterator, Iterable
from dataclasses import dataclass
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy.orm import Session

from app.core.exceptions import BizError
from app.db.models import ModelConfig
from app.model_gateway.gateway import build_llm
from app.runtime.agent_config import usable_model
from app.services import chat_runner, chat_turn, prompt_template_service, run_service
from app.services.chat_events import EventStream, StreamState
from app.services.chat_service import ChatContext

logger = logging.getLogger(__name__)

# 渲染后系统提示词的上限：变量取值也能很长，只限模板内容拦不住
MAX_PROMPT_CHARS = 100_000


@dataclass(frozen=True)
class PromptDebugTurn:
    """一次试问要用到的全部东西。流式阶段不再查库，所以不用在整个回答期间占着一个数据库连接。"""

    model: ModelConfig
    llm: Any
    system_prompt: str
    messages: list


def prepare(db: Session, *, content: str, variables: list[dict], values: dict, model_id: int, params: dict,
            message: str, history: Iterable[dict]) -> PromptDebugTurn:
    """渲染提示词并装好模型。所有拒绝都在建流之前：消息全空白、引用未声明的变量、缺必填变量、渲染后过长、模型不可用都是 400。"""
    chat_turn.validate_message(message)
    system_prompt = prompt_template_service.render_draft(content, variables, values)
    if len(system_prompt) > MAX_PROMPT_CHARS:
        raise BizError(400, f"代入变量后的提示词有 {len(system_prompt)} 字，超过上限 {MAX_PROMPT_CHARS} 字")
    model = usable_model(db, model_id)
    messages = [HumanMessage(content=h["content"]) if h["role"] == "user" else AIMessage(content=h["content"]) for h in history]
    return PromptDebugTurn(model=model, llm=build_llm(model, params), system_prompt=system_prompt, messages=[*messages, HumanMessage(content=message)])


async def stream(turn: PromptDebugTurn) -> AsyncIterator[dict]:
    """事件形状与装配页调试一致：prompt（代入变量后的系统提示词）→ reasoning / delta / llm_usage → done（用量、耗时、成本）或 error。"""
    ctx = ChatContext(model=turn.model, llm=turn.llm, tools=[], system_prompt=turn.system_prompt, citations=[], history_messages=turn.messages)
    state = StreamState()
    events = EventStream(f"prompt-{uuid.uuid4().hex[:12]}")
    started = time.perf_counter()
    yield events.emit("prompt", system_prompt=turn.system_prompt[:chat_runner.PROMPT_EVENT_MAX_CHARS], history_count=len(turn.messages) - 1)
    try:
        async for event in chat_runner._agent_events(ctx, state, events, started, run_id=None, tool_result_chars=0, trace=False, source="debug"):
            yield event
    except Exception as e:
        if isinstance(e, BizError):
            logger.warning("提示词调试以业务错误结束 model=%s：%s", turn.model.id, e)
        else:
            logger.exception("提示词调试失败 model=%s", turn.model.id)
        yield events.emit("error", message=chat_runner.public_error(e), finished_reason="error")
        return
    usage = state.usage()
    metrics = {"first_token_ms": state.first_token_ms, "latency_ms": int((time.perf_counter() - started) * 1000),
               "cost": run_service._cost(usage, turn.model), "model_id": turn.model.id, "model_name": turn.model.name}
    yield events.emit("done", usage=usage, metrics=metrics, finished_reason="completed")
