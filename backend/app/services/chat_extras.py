"""回答之后的附加小任务：自动起会话标题（docs/15 CH-20，FR-059）与追问建议（CH-16，FR-064）。

两者都要多调一次模型，共同的规矩（D-25）：
- 默认关。标题按全局开关，追问按智能体开；
- 只在这一轮回答结束之后跑，绝不和正在生成的回答抢模型 —— 2026-08-29 标题生成与主对话并发调用，单 GPU 的模型排队，
  对话整个卡死，当时的实现因此被撤掉；
- 用量计进那一轮运行的 token 与成本，但不新建运行记录，不算一次对话；
- 失败只记日志：没有标题就还是首句，没有追问就不显示，都不该让使用者看到错误。

优先用系统默认的任务模型，没配就用这一轮实际回答的模型。
"""
import asyncio
import logging
import re
import threading
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.config import settings
from app.core.exceptions import BizError
from app.db.models import ApiKey, Conversation, Message, ModelConfig, Run
from app.db.session import SessionLocal
from app.model_gateway.gateway import build_llm, guarded_ainvoke, guarded_invoke, usage_of
from app.runtime.agent_config import resolve_live_config
from app.services import api_key_service, conversation_service, model_service, run_service, settings_service

logger = logging.getLogger(__name__)

# 喂给模型的问答各取多长：起标题、猜下一问只需要看出话题，整段回答塞进去只会更慢更贵
QUESTION_CHARS = 500
ANSWER_CHARS = 2000
SUGGESTIONS_MAX = 3
SUGGESTION_MAX_CHARS = 60  # 提示词要求 30 字以内；更长的多半是模型在解释，不是一个问题
DISCONNECT_POLL_SECONDS = 0.3  # 多久看一次使用者是不是已经发了新消息（浏览器会断开这个请求）

# 行首的编号与列表符号："1. "、"2、"、"- "；只认后面跟着分隔符的数字，"2024 年的标准呢"不会被削掉开头
_BULLET = re.compile(r"^\s*(?:[-*•·]\s*|[（(]?\d{1,2}[.、)）:：]\s*)")
_THINKING = re.compile(r"<think>.*?</think>", re.DOTALL)  # 有的本地推理服务把思维链混在正文里返回
_QUOTES = "\"'“”‘’「」『』《》`*# "


def _reply_lines(content: object) -> list[str]:
    """模型返回的正文 → 去掉思维链、编号与引号之后的非空行。"""
    text = _THINKING.sub("", content if isinstance(content, str) else "")
    lines = (_BULLET.sub("", line).strip(_QUOTES) for line in text.splitlines())
    return [line for line in lines if line]


def _dialog_text(question: str, answer: str) -> str:
    return f"【使用者】\n{question[:QUESTION_CHARS]}\n\n【助手】\n{answer[:ANSWER_CHARS]}"


def _task_model(db: Session, answered_by: int | None) -> ModelConfig | None:
    """附加任务用哪个模型：系统任务模型优先，其次这一轮实际回答的模型；都不可用返回 None，这次就不做。"""
    model = model_service.system_task_model(db)
    if model is None and answered_by is not None:
        model = db.get(ModelConfig, answered_by)
    return model if model is not None and model.is_enabled else None


# ---------------------------------------------------------------- 自动起标题

# 同时最多起几个标题：抢不到就算了，标题保持首句，不排队 —— 排队等于把压力攒到下一波对话上
_TITLE_SLOTS = threading.Semaphore(2)


def _title_question(db: Session, conversation_id: int) -> str | None:
    """这个会话该不该起标题：界面里的会话、标题还是自动取的首句、而且只问过一句。该起就返回那一句问题。"""
    conv = db.get(Conversation, conversation_id)
    if conv is None or conv.channel != conversation_service.CHANNEL_UI or conv.title_source != "auto":
        return None
    questions = conversation_service.live_messages(db, conversation_id).filter(Message.role == "user").order_by(Message.id).limit(2).all()
    return questions[0].content if len(questions) == 1 else None


def _title_from(content: object) -> str | None:
    """模型返回 → 标题；空的、明显过长的（模型在写说明而不是起标题）当作没起成。"""
    lines = _reply_lines(content)
    title = re.sub(r"^标题\s*[:：]\s*", "", lines[0]).strip(_QUOTES + "。．.，,；;") if lines else ""
    return title if 0 < len(title) <= settings.CHAT_TITLE_MAX_LEN else None


def generate_title(conversation_id: int, model_id: int, run_id: int, answer: str) -> bool:
    """给会话起标题并写回，返回有没有改。自己开会话，可在后台线程里直接调用。"""
    db = SessionLocal()
    try:
        # 开始前再核对一次：线程排到时使用者可能已经发了第二句、或自己改了标题，那就不必再花这次调用
        question = _title_question(db, conversation_id)
        model = _task_model(db, model_id) if question else None
        if question is None or model is None:
            return False
        prompt = ("给下面这轮对话起一个标题，概括在聊什么。要求：不超过 15 个字；不加引号、不加句号、不写“标题：”；"
                  "语言与使用者一致；只输出标题本身。\n\n" + _dialog_text(question, answer))
        llm = build_llm(model)
        db.expunge(model)  # 脱离会话：下面提交后还要读它的名字与单价，不为此再占一次连接
        db.commit()  # 模型要跑几秒，先把数据库连接还回去
        reply = guarded_invoke(model, llm, prompt, purpose="title", run_id=run_id)
        run_service.add_extra_usage(db, run_id, usage_of(reply), model)
        title = _title_from(reply.content)
        if title is None:
            logger.warning("自动标题不可用，保留原标题 conversation_id=%s", conversation_id)
            return False
        # 条件写在 UPDATE 里：等模型的几秒内使用者自己改了标题，就不能再盖掉。updated_at 写回自身，不把会话顶到列表最前
        changed = db.query(Conversation).filter(Conversation.id == conversation_id, Conversation.title_source == "auto").update(
            {"title": title, "title_source": "model", "updated_at": Conversation.updated_at}, synchronize_session=False)
        db.commit()
        return bool(changed)
    finally:
        db.close()


def schedule_title(db: Session, conversation_id: int, model_id: int, run_id: int, answer: str) -> bool:
    """首轮回答结束后在后台起标题，返回有没有安排（done 事件据此告诉前端稍后来取新标题）。

    在下发 done **之前**调用：客户端收到 done 就可能断开，写在 yield 之后的代码不一定会执行。
    此时回答与运行记录都已落库，不会拖慢 done —— 这里只查两次库、起一个线程。
    """
    if not settings_service.runtime_value("chat_auto_title_enabled") or not answer.strip():
        return False
    if _title_question(db, conversation_id) is None or not _TITLE_SLOTS.acquire(blocking=False):
        return False

    def _run():
        try:
            generate_title(conversation_id, model_id, run_id, answer)
        except Exception as e:  # 起标题失败不影响任何东西，标题保持首句；模型的报错原文已在调用日志里
            logger.warning("自动起标题失败，保留原标题 conversation_id=%s：%s: %s", conversation_id, type(e).__name__, e)
        finally:
            _TITLE_SLOTS.release()

    threading.Thread(target=_run, name=f"title-{conversation_id}", daemon=True).start()
    return True


# ---------------------------------------------------------------- 追问建议

@dataclass(frozen=True)
class _SuggestionJob:
    """要去问模型的一次追问建议：准备阶段查好一切，等模型的时候不占数据库连接。"""

    message_id: int
    question: str
    prompt: str
    model: ModelConfig
    llm: Any
    run_id: int | None


# 正在生成的回答 id：同一条回答被两个标签页同时请求时只调一次模型，后来的那个直接拿空列表。
# 只在事件循环线程里读写，不需要加锁；后端是单进程部署，多进程时最多多花一次调用，不会出错
_suggesting: set[int] = set()


def _suggestions_from(content: object, question: str) -> list[str]:
    """模型返回 → 最多 3 个不重复、长短合适、又不是把刚才的问题再问一遍的问题。"""
    lines = [line for line in dict.fromkeys(_reply_lines(content)) if len(line) <= SUGGESTION_MAX_CHARS and line != question.strip()]
    return lines[:SUGGESTIONS_MAX]


def _prepare_suggestions(db: Session, conversation_id: int, message_id: int, caller: conversation_service.Caller,
                         api_key: ApiKey | None) -> list[str] | _SuggestionJob:
    """校验并准备：已经有结果、或这条回答不适合给追问时直接返回列表，否则返回要去问模型的内容。

    归属不符 404；不是智能体对话、智能体没开这个功能 400 —— 前端按资料里的开关决定要不要调，走到这里说明调用方用错了。
    不是最后一条、没有正常答完、会话又在生成了，都不算错，返回空列表：使用者手快一点就会发生。
    """
    message = conversation_service.get_owned_message(db, conversation_id, message_id, caller)
    if message.role != "assistant":
        raise BizError(400, "只能对助手的回答生成追问建议")
    conv = db.get(Conversation, conversation_id)
    if conv is None or conv.agent_id is None:
        raise BizError(400, "只有智能体对话有追问建议")
    api_key_service.check_agent_scope(api_key, conv.agent_id)
    live = resolve_live_config(db, conv.agent_id)
    if not live.chat_config["suggested_questions"]:
        raise BizError(400, "这个智能体没有开启追问建议")
    if message.suggested_questions is not None:
        return message.suggested_questions
    last_two = conversation_service.live_messages(db, conversation_id).order_by(Message.id.desc()).limit(2).all()
    if len(last_two) < 2 or last_two[0].id != message_id or last_two[1].role != "user" \
            or message.status != "complete" or not message.content.strip():
        return []
    question = last_two[1].content
    run = db.get(Run, message.run_id) if message.run_id else None
    model = _task_model(db, run.model_id if run is not None else live.model_id)
    if model is None:
        return []
    prompt = ("下面是使用者与助手的一轮对话。请猜出使用者接下来最可能想问助手的 3 个问题。要求：用使用者的口吻；"
              "每个不超过 30 个字；与这个话题直接相关，并且助手有可能答得上来；不要重复已经问过的问题；"
              "语言与使用者一致；每行一个，只输出问题本身，不要编号、不要解释。\n\n" + _dialog_text(question, message.content))
    job = _SuggestionJob(message_id, question, prompt, model, build_llm(model), run.id if run is not None else None)
    db.expunge(model)  # 脱离会话：等模型时在事件循环里读它的名字，不能触发一次同步查库
    db.commit()  # 模型要跑几秒，先把数据库连接还回去
    return job


def _save_suggestions(job: _SuggestionJob, reply: Any) -> list[str]:
    db = SessionLocal()
    try:
        questions = _suggestions_from(reply.content, job.question)
        db.query(Message).filter(Message.id == job.message_id).update({Message.suggested_questions: questions}, synchronize_session=False)
        db.commit()
        if job.run_id is not None:
            run_service.add_extra_usage(db, job.run_id, usage_of(reply), job.model)
        return questions
    finally:
        db.close()


async def _wait_gone(disconnected: Callable[[], Awaitable[bool]]) -> None:
    while not await disconnected():
        await asyncio.sleep(DISCONNECT_POLL_SECONDS)


async def suggest_questions(db: Session, conversation_id: int, message_id: int, caller: conversation_service.Caller,
                            api_key: ApiKey | None, disconnected: Callable[[], Awaitable[bool]]) -> list[str]:
    """最后一条回答的追问建议，最多 3 个。结果记在回答上，重复请求不再调模型。

    等模型期间使用者发了新消息（浏览器断开这个请求）就立刻取消那次调用，把算力让给新问题；
    超时、模型报错、熔断一律返回空列表并记 WARN，不缓存 —— 下次打开还能再试。
    """
    prepared = await run_in_threadpool(_prepare_suggestions, db, conversation_id, message_id, caller, api_key)
    if isinstance(prepared, list):
        return prepared
    if message_id in _suggesting:
        return []
    _suggesting.add(message_id)
    call = asyncio.ensure_future(guarded_ainvoke(prepared.model, prepared.llm, prepared.prompt, purpose="suggest", run_id=prepared.run_id))
    gone = asyncio.ensure_future(_wait_gone(disconnected))
    try:
        await asyncio.wait({call, gone}, timeout=settings.CHAT_SUGGESTIONS_TIMEOUT_SECONDS, return_when=asyncio.FIRST_COMPLETED)
        if not call.done():
            if not gone.done():
                logger.warning("追问建议超时（%s 秒），这次不显示 message_id=%s", settings.CHAT_SUGGESTIONS_TIMEOUT_SECONDS, message_id)
            return []
        return await run_in_threadpool(_save_suggestions, prepared, call.result())
    except Exception as e:  # 模型报错或熔断：附加功能不该让使用者看到错误；报错原文已在调用日志里
        logger.warning("追问建议生成失败，这次不显示 message_id=%s：%s: %s", message_id, type(e).__name__, e)
        return []
    finally:
        gone.cancel()
        call.cancel()  # 已经结束的任务取消是空操作；没结束的（超时、断开）在这里真正中断上游请求
        _suggesting.discard(message_id)
