"""助手回答的赞 / 踩（docs/15 CH-09）：对话页的评价写入、清除，以及智能体管理面的反馈列表。

归属校验只有 conversation_service 一处：评价 / 清除走与读会话相同的 Caller（别人的 404）。
一条消息只有一条反馈（message_id 唯一约束），重复提交同一条是 upsert，不新增行。
"""
from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.core.exceptions import BizError
from app.core.pagination import PageParams, paginate
from app.db.models import Agent, ApiKey, Conversation, Message, MessageFeedback, User
from app.db.session import rows_to_dict
from app.services import conversation_service

# 原因白名单：与前端 constants/feedback.ts 一一对应。like 与 dislike 各自一组，混用或未知值 422。
LIKE_REASONS = ("accurate", "helpful", "well_formatted")
DISLIKE_REASONS = ("inaccurate", "irrelevant", "incomplete", "citation_wrong", "format", "unsafe", "other")
COMMENT_MAX_LENGTH = 500


def _normalize_reasons(rating: str, reasons: list[str] | None) -> list[str]:
    """按 rating 校验原因并去重（保留首次出现的顺序）：不在白名单或与 rating 不匹配 422。"""
    allowed = LIKE_REASONS if rating == "like" else DISLIKE_REASONS
    normalized: list[str] = []
    for reason in reasons or []:
        if reason not in allowed:
            raise BizError(422, "反馈原因不合法")
        if reason not in normalized:
            normalized.append(reason)
    return normalized


def _owned_message(db: Session, conversation_id: int, message_id: int, caller: conversation_service.Caller) -> Message:
    """会话归属 + 消息属于该会话；任一不满足都 404，不暴露别的消息是否存在。"""
    conv = conversation_service.get_owned_conversation(db, conversation_id, caller)
    message = db.get(Message, message_id)
    if message is None or message.conversation_id != conv.id:
        raise BizError(404, "消息不存在")
    return message


def upsert_feedback(db: Session, conversation_id: int, message_id: int, caller: conversation_service.Caller, rating: str,
                     reasons: list[str] | None = None, comment: str | None = None) -> dict:
    """提交 / 修改一条反馈（幂等 upsert）：只能评助手消息，评用户消息 400。"""
    message = _owned_message(db, conversation_id, message_id, caller)
    if message.role != "assistant":
        raise BizError(400, "只能评价助手的回答")
    if comment is not None and len(comment) > COMMENT_MAX_LENGTH:
        raise BizError(422, f"补充说明不能超过 {COMMENT_MAX_LENGTH} 字")
    normalized = _normalize_reasons(rating, reasons)
    # 数据库层 upsert：并发重复提交撞唯一约束时按更新处理，不会 500、也不会多出一行。
    stmt = pg_insert(MessageFeedback).values(
        message_id=message.id, conversation_id=message.conversation_id, rating=rating,
        reasons=normalized, comment=comment or None,
    ).on_conflict_do_update(
        index_elements=[MessageFeedback.message_id],
        set_={"conversation_id": message.conversation_id, "rating": rating, "reasons": normalized,
              "comment": comment or None, "updated_at": func.now()},
    )
    db.execute(stmt)
    db.commit()
    return {"rating": rating, "reasons": normalized, "comment": comment or None}


def delete_feedback(db: Session, conversation_id: int, message_id: int, caller: conversation_service.Caller) -> None:
    """清除一条反馈：没有也返回成功（幂等），消息不属于该会话仍是 404。"""
    _owned_message(db, conversation_id, message_id, caller)
    db.query(MessageFeedback).filter(MessageFeedback.message_id == message_id).delete()
    db.commit()


def list_agent_feedbacks(db: Session, agent_id: int, params: PageParams, rating: str | None = None) -> dict:
    """智能体管理面的反馈列表（docs/15 CH-09）：分页 + 按 rating 筛选，按创建时间倒序。

    关联数据一页批量查：回答正文、会话归属、用户名、Key 前缀各一次 IN，不逐行查库。
    agent 不存在 404；API Key 与 caller 由路由的角色依赖拦下（403）。
    """
    if db.get(Agent, agent_id) is None:
        raise BizError(404, "智能体不存在")
    query = (db.query(MessageFeedback)
             .join(Message, MessageFeedback.message_id == Message.id)
             .join(Conversation, MessageFeedback.conversation_id == Conversation.id)
             .filter(Conversation.agent_id == agent_id))
    if rating:
        query = query.filter(MessageFeedback.rating == rating)
    page = paginate(query.order_by(MessageFeedback.created_at.desc(), MessageFeedback.id.desc()), params)
    rows: list[MessageFeedback] = page["items"]
    message_ids = {r.message_id for r in rows}
    conversation_ids = {r.conversation_id for r in rows}
    contents = rows_to_dict(db.query(Message.id, Message.content).filter(Message.id.in_(message_ids)).all()) if message_ids else {}
    conversations = {c.id: c for c in db.query(Conversation).filter(Conversation.id.in_(conversation_ids)).all()} if conversation_ids else {}
    user_ids = {c.user_id for c in conversations.values() if c.user_id}
    usernames = rows_to_dict(db.query(User.id, User.username).filter(User.id.in_(user_ids)).all()) if user_ids else {}
    key_ids = {c.api_key_id for c in conversations.values() if c.api_key_id}
    prefixes = rows_to_dict(db.query(ApiKey.id, ApiKey.key_prefix).filter(ApiKey.id.in_(key_ids)).all()) if key_ids else {}

    def rater(conv: Conversation | None) -> str:
        if conv is None:
            return "-"
        if conv.channel == "api" and conv.api_key_id:
            prefix = prefixes.get(conv.api_key_id) or "API Key"
            return f"{prefix} / {conv.end_user}" if conv.end_user else prefix
        return usernames.get(conv.user_id) or f"用户#{conv.user_id}"

    page["items"] = [{
        "id": r.id, "message_id": r.message_id, "conversation_id": r.conversation_id, "rating": r.rating,
        "reasons": r.reasons or [], "comment": r.comment,
        "answer_excerpt": (contents.get(r.message_id) or "")[:200],
        "rater": rater(conversations.get(r.conversation_id)),
        "created_at": r.created_at.isoformat(),
    } for r in rows]
    return page
