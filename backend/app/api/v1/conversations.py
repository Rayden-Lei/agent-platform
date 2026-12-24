"""会话（Conversation）路由：当前调用方的会话列表、消息记录与删除。

本模块任意登录用户（JWT / API Key）可访问，数据归属校验在 service 层完成：登录只看本人在界面里的会话，
API Key 只看这个 Key 建的、且 end_user 一致的会话（docs/15 3.7.1）。end_user 只对 API Key 生效，登录请求带了 400。
分享访客的会话走 /public/shares/{code}/conversations（访客专用结构）。
"""

from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy.orm import Session

from app.core.batch import BatchIn, run_batch
from app.core.deps import current_api_key, get_current_user
from app.core.pagination import PageParams, page_params
from app.db.models import User
from app.db.session import get_db
from app.schemas import CALLER_ID_PATTERN
from app.services import chat_extras, conversation_service, feedback_service

router = APIRouter(prefix="/conversations", tags=["conversations"])

EndUser = Query(None, pattern=CALLER_ID_PATTERN, description="API Key 调用方的终端用户标识（与发起对话时一致）")


def _caller(request: Request, user: User, end_user: str | None) -> conversation_service.Caller:
    return conversation_service.caller_for(user, current_api_key(request), end_user)


class ConversationUpdateIn(BaseModel):
    """改标题 / 置顶（docs/15 CH-11）：title 去首尾空白后 1～100 字；两个字段至少给一个，都不给 422。"""

    title: str | None = Field(None, min_length=1, max_length=conversation_service.TITLE_MAX_LENGTH)
    pinned: bool | None = None

    @field_validator("title", mode="before")
    @classmethod
    def _strip_title(cls, value):
        return value.strip() if isinstance(value, str) else value

    @model_validator(mode="after")
    def _at_least_one(self):
        if self.title is None and self.pinned is None:
            raise ValueError("title 与 pinned 至少提供一个")
        return self


class ConversationBatchIn(BatchIn[Literal["delete"]]):
    """批量会话操作：action 只接受 "delete"，其余值 422（docs/15 CH-11）。"""


class FeedbackIn(BaseModel):
    """回答反馈请求体：rating 只能是 like / dislike；原因白名单在服务层按 rating 校验，comment ≤500。"""

    rating: Literal["like", "dislike"]
    reasons: list[str] = Field(default_factory=list)
    comment: str | None = Field(None, max_length=feedback_service.COMMENT_MAX_LENGTH)

    @field_validator("comment", mode="before")
    @classmethod
    def _strip_comment(cls, value):
        if isinstance(value, str):
            return value.strip() or None
        return value


# 固定路径必须声明在 /{conversation_id} 之前，否则 "batch" 会被当成会话 id 解析失败
@router.post("/batch")
def batch_conversations(data: ConversationBatchIn, request: Request, end_user: str | None = EndUser,
                        db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """批量删除会话（docs/15 CH-11）：逐条按同一归属校验执行，别人的 id 记失败、不删。"""
    caller = _caller(request, user, end_user)
    return run_batch(db, data.unique_ids(), lambda conversation_id: conversation_service.delete_conversation(db, conversation_id, caller))


@router.put("/{conversation_id}")
def update_conversation(conversation_id: int, data: ConversationUpdateIn, request: Request, end_user: str | None = EndUser,
                        db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """改会话标题 / 置顶（docs/15 CH-11）：权限与 GET 详情相同，返回结构同列表项。"""
    return conversation_service.update_conversation(db, conversation_id, _caller(request, user, end_user), data.title, data.pinned)


@router.get("/{conversation_id}/export")
def export_conversation(conversation_id: int, request: Request, format: Literal["markdown", "json"] = Query("markdown"),
                        end_user: str | None = EndUser, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """导出会话为 Markdown / JSON 附件（docs/15 CH-11）：超过 2000 条 400；中文名同时给 ASCII 与 RFC 5987 文件名。"""
    result = conversation_service.export_conversation(db, conversation_id, _caller(request, user, end_user), format)
    ext = "json" if format == "json" else "md"
    disposition = f"attachment; filename=\"conversation-{conversation_id}.{ext}\"; filename*=UTF-8''{quote(result['filename'], safe='')}"
    return Response(content=result["content"], media_type=result["media_type"], headers={"Content-Disposition": disposition})


@router.put("/{conversation_id}/messages/{message_id}/feedback")
def put_message_feedback(conversation_id: int, message_id: int, data: FeedbackIn, request: Request,
                         end_user: str | None = EndUser, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """提交 / 修改助手回答的赞 / 踩（docs/15 CH-09）：幂等 upsert，只能评助手消息。"""
    return feedback_service.upsert_feedback(db, conversation_id, message_id, _caller(request, user, end_user),
                                             data.rating, data.reasons, data.comment)


@router.delete("/{conversation_id}/messages/{message_id}/feedback")
def delete_message_feedback(conversation_id: int, message_id: int, request: Request, end_user: str | None = EndUser,
                            db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """清除助手回答的反馈：没有也返回成功（幂等）。"""
    feedback_service.delete_feedback(db, conversation_id, message_id, _caller(request, user, end_user))
    return {"code": 0, "message": "ok"}


@router.post("/{conversation_id}/messages/{message_id}/suggested-questions")
async def suggest_questions(conversation_id: int, message_id: int, request: Request, end_user: str | None = EndUser,
                            db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """最后一条回答的追问建议（docs/15 CH-16），最多 3 个；已经生成过的直接返回，不再调模型。
    会多花一次模型调用，所以要智能体开了才能用（没开 400）；超时、模型报错都返回空列表。断开这个请求即取消生成。"""
    items = await chat_extras.suggest_questions(db, conversation_id, message_id, _caller(request, user, end_user),
                                                current_api_key(request), request.is_disconnected)
    return {"items": items}


@router.get("")
def list_conversations(
    request: Request,
    params: PageParams = Depends(page_params),
    kind: Literal["model", "agent", "workflow"] | None = Query(None, description="对话类型；不传则不限类型"),
    target_id: int | None = Query(None, description="按对话对象过滤（模型 / 智能体 / 工作流的 id），必须同时给 kind"),
    q: str | None = Query(None, max_length=64, description="标题模糊匹配"),
    end_user: str | None = EndUser,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """当前调用方的会话列表（分页），可按对话类型与对象过滤、按标题搜索；附消息数与对象名。

    三种对话共用一个列表接口（docs/17 §3.7）：kind 决定对话页的页签，target_id 决定"只看这个对象的会话"。
    原来的 agent_id 过滤已随对话分类型一次切换掉，不再兼容。
    """
    return conversation_service.list_conversations(db, _caller(request, user, end_user), params, kind, target_id, q)


@router.get("/{conversation_id}")
def get_conversation(conversation_id: int, request: Request, end_user: str | None = EndUser, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """单个会话，结构同列表项；不属于当前调用方的 404（不暴露存在性）。"""
    return conversation_service.get_conversation(db, conversation_id, _caller(request, user, end_user))


@router.get("/{conversation_id}/messages")
def list_messages(
    conversation_id: int,
    request: Request,
    end_user: str | None = EndUser,
    full_tool_results: bool = Query(False, description="返回落库的完整工具结果（≤ 8000 字），仅 admin / developer 的登录请求可用"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """指定会话下的消息列表。会话归属校验在 service 层完成。
    工具结果默认与实时事件同长（200 字）；排查时 admin / developer 带 full_tool_results=true 取库里那份（≤ 8000）。"""
    full_allowed = current_api_key(request) is None and user.role in ("admin", "developer")
    return conversation_service.list_messages(db, conversation_id, _caller(request, user, end_user), full_tool_results, full_allowed)


@router.delete("/{conversation_id}")
def delete_conversation(conversation_id: int, request: Request, end_user: str | None = EndUser, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """删除指定会话（含其消息）。"""
    conversation_service.delete_conversation(db, conversation_id, _caller(request, user, end_user))
    return {"code": 0, "message": "ok"}
