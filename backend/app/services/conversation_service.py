import json
from dataclasses import dataclass

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import settings
from app.core.exceptions import BizError
from app.core.limits import TOOL_RESULT_STORE_CHARS
from app.core.pagination import PageParams, paginate
from app.db.session import rows_to_dict
from app.db.models import Agent, ApiKey, Conversation, Message, MessageFeedback, ModelConfig, User, Workflow
from app.services import chat_attachment_service

# 三种对话类型（docs/17 §3.1）：模型对话、智能体对话、工作流对话。
# 定义放在会话模块：kind 是会话的列，归属判定、列表过滤、序列化都在这里，别处按 kind 分支时引用它。
KIND_MODEL = "model"
KIND_AGENT = "agent"
KIND_WORKFLOW = "workflow"
KINDS = (KIND_MODEL, KIND_AGENT, KIND_WORKFLOW)

# 类型 → 会话上记录归属的列名。互斥由 DB 约束兜底（models.Conversation 的 ck_conversations_kind）
TARGET_COLUMN = {KIND_MODEL: "model_id", KIND_AGENT: "agent_id", KIND_WORKFLOW: "workflow_id"}

# 有效消息（docs/15 CH-06、D-23）：被"重新生成"替换掉的回答打了失效时间，行保留但不再算会话内容。
# 上下文装配、GET messages、导出、消息数、最后一条预览、摘要折叠全部只看有效消息，口径只在这一处定义。
MESSAGE_IS_LIVE = Message.superseded_at.is_(None)


def live_messages(db: Session, conversation_id: int):
    """一个会话的有效消息查询（未排序，调用方按需 order_by / limit）。"""
    return db.query(Message).filter(Message.conversation_id == conversation_id, MESSAGE_IS_LIVE)


def context_messages(db: Session, conversation_id: int):
    """进模型上下文与摘要折叠的消息（未排序）：有效消息里再去掉 failed 的回答与空正文的回答（docs/15 CH-06）。

    failed 的正文是出错前的半截，喂给模型等于让它接着一段残缺的"自己的回答"往下说；空正文（停止时一个字都没生成）
    对模型没有意义，部分厂商还会拒收空的 assistant 消息。被停止但已有正文的回答照常进上下文：使用者已经看到了它。
    三种对话的上下文装配（chat_service、model_chat）与摘要折叠都走这里，口径只有这一处。
    """
    return live_messages(db, conversation_id).filter(Message.status != "failed", Message.content != "")


CHANNEL_UI = "ui"
CHANNEL_API = "api"
CHANNEL_SHARE = "share"
# 会话通道 → 运行记录的来源（run_service.RUN_SOURCES）
RUN_SOURCE_OF = {CHANNEL_UI: "chat", CHANNEL_API: "api_key", CHANNEL_SHARE: "share"}


# ---------- 会话通道与归属（docs/15 3.7.1、3.6）：全仓只有这一处判定，对话、/conversations、分享访客都走它 ----------

@dataclass(frozen=True)
class Caller:
    """会话的调用方：通道 + 归属。会话只属于这五项与它完全一致的调用方（建会话时也按这五项写入）——
    ui：本人在界面里；api：某个 Key（与同一个 end_user），user_id 是 Key 的归属人；
    share：某条分享链接的访客——公开模式 user_id 是分享创建者、end_user 是访客 id，"仅登录"模式 user_id 是访客本人、end_user 为空。
    2026-10-05 前只比 user_id：Key 能读删归属人在界面里的全部会话，同一个 Key 下所有终端用户的会话互相可见。"""

    channel: str
    user_id: int
    api_key_id: int | None = None
    end_user: str | None = None
    share_id: int | None = None


def check_end_user(api_key: ApiKey | None, end_user: str | None) -> None:
    """end_user 只对 API Key 生效：登录请求带了 400（界面里的会话按本人隔离，不存在"终端用户"）。"""
    if api_key is None and end_user is not None:
        raise BizError(400, "end_user 只能在 API Key 调用时传")


def caller_for(user: User, api_key: ApiKey | None = None, end_user: str | None = None) -> Caller:
    """登录用户或 API Key 请求的调用方（分享访客的见 share_service.Guest.caller）。"""
    check_end_user(api_key, end_user)
    if api_key is None:
        return Caller(CHANNEL_UI, user.id)
    return Caller(CHANNEL_API, user.id, api_key_id=api_key.id, end_user=end_user)


def owns(conv: Conversation, caller: Caller) -> bool:
    """会话是否属于该调用方：通道、用户、Key、终端用户、分享五项都一致（都为空也算一致）。"""
    return (conv.channel, conv.user_id, conv.api_key_id, conv.end_user, conv.share_id) == \
        (caller.channel, caller.user_id, caller.api_key_id, caller.end_user, caller.share_id)


def _owned_filter(query, caller: Caller):
    """列表用的同一口径（SQL 写法）；为空的项按"为空"过滤，不是"不限"——end_user 为空时只取没有终端用户的会话。"""
    pairs = ((Conversation.channel, caller.channel), (Conversation.user_id, caller.user_id), (Conversation.api_key_id, caller.api_key_id),
             (Conversation.end_user, caller.end_user), (Conversation.share_id, caller.share_id))
    return query.filter(*[column.is_(None) if value is None else column == value for column, value in pairs])


def get_owned_conversation(db: Session, conversation_id: int, caller: Caller) -> Conversation:
    """取属于该调用方的会话；不属于的一律按 404 处理，避免泄露会话存在性。"""
    conv = db.get(Conversation, conversation_id)
    if conv is None or not owns(conv, caller):
        raise BizError(404, "会话不存在")
    return conv


def get_owned_message(db: Session, conversation_id: int, message_id: int, caller: Caller) -> Message:
    """会话归属 + 消息属于该会话；任一不满足都 404，不暴露别的消息是否存在。反馈与追问建议共用。"""
    conv = get_owned_conversation(db, conversation_id, caller)
    message = db.get(Message, message_id)
    if message is None or message.conversation_id != conv.id:
        raise BizError(404, "消息不存在")
    return message


def owned_conversations(db: Session, caller: Caller, kind: str | None = None, target_id: int | None = None, q: str | None = None):
    """属于该调用方的会话查询（按更新时间倒序，id 作副键），列表与分享访客的会话列表共用。

    kind 与 target_id 是对话分类型后的过滤口径（docs/17 §3.7）：对话页左侧只列"这一类对话、这一个对象"的会话。
    只给 kind 不给 target_id 时列该类型的全部会话（工作台"最近会话"用不到，但接口口径要完整）。
    """
    query = _owned_filter(db.query(Conversation), caller)
    if kind:
        query = query.filter(Conversation.kind == kind)
    if target_id:
        if kind is None:
            raise BizError(400, "按对象过滤会话时必须同时指定对话类型 kind")
        query = query.filter(getattr(Conversation, TARGET_COLUMN[kind]) == target_id)
    if q:
        query = query.filter(Conversation.title.ilike(f"%{q}%"))
    # 置顶的在前（pinned_at DESC，NULL 排最后），其余仍按最近活跃倒序；id 作副键保证翻页稳定。
    # 改标题 / 置顶时显式保留 updated_at，不动"最近消息"语义（见 update_conversation）。
    return query.order_by(Conversation.pinned_at.desc().nullslast(), Conversation.updated_at.desc(), Conversation.id.desc())


def list_conversations(db: Session, caller: Caller, params: PageParams, kind: str | None = None, target_id: int | None = None,
                       q: str | None = None) -> dict:
    """分页列出属于该调用方的会话（登录：本人在界面里的；API Key：这个 Key 与同一个 end_user 建的），
    可按对话类型与对象过滤、按标题模糊搜索，按更新时间倒序（最近活跃在前）。
    附带消息数与对象名：消息数用一次分组查询，三种类型的名字各一次 IN 查询，不逐行查库。"""
    page = paginate(owned_conversations(db, caller, kind, target_id, q), params)
    page["items"] = _serialize(db, page["items"])
    return page


def get_conversation(db: Session, conversation_id: int, caller: Caller) -> dict:
    """单个会话，结构同列表项；不属于该调用方 404。对话页只带 conversation 深链时据此定位对话类型与对象。"""
    return _serialize(db, [get_owned_conversation(db, conversation_id, caller)])[0]


def names_of(db: Session, rows: list[Conversation]) -> dict:
    """三种类型的对象名各批量查一次，返回 {(kind, id): 名字}。删掉对象后会话随外键级联消失，查不到即返回 None。

    公开给管理面（conversation_log_service）复用：对象名的口径只有这一处，别处再写一份必然漂移。
    """
    ids_of = {kind: {getattr(c, column) for c in rows if c.kind == kind and getattr(c, column)} for kind, column in TARGET_COLUMN.items()}
    tables = {KIND_MODEL: ModelConfig, KIND_AGENT: Agent, KIND_WORKFLOW: Workflow}
    names: dict = {}
    for kind, table in tables.items():
        ids = ids_of[kind]
        if not ids:
            continue
        for row_id, name in db.query(table.id, table.name).filter(table.id.in_(ids)).all():
            names[(kind, row_id)] = name
    return names


def message_counts(db: Session, conversation_ids: list[int]) -> dict:
    """一批会话的消息数，一次分组查询，返回 {会话 id: 条数}。空集合不发查询。

    公开给管理面（conversation_log_service）复用：列表项的 message_count 只有这一个算法。
    """
    if not conversation_ids:
        return {}
    return rows_to_dict(db.query(Message.conversation_id, func.count(Message.id))
                        .filter(Message.conversation_id.in_(conversation_ids), MESSAGE_IS_LIVE)
                        .group_by(Message.conversation_id).all())


def last_message_previews(db: Session, conversation_ids: list[int], limit: int = 140) -> dict[int, str]:
    """一批会话最后一条消息的纯文本预览（列表行用，一次窗口查询，不逐条回查）。

    只用于展示：换行压成空格、超长截断；Markdown 标记不在这里解析，前端按普通文本展示。
    """
    if not conversation_ids:
        return {}
    ranked = (
        db.query(
            Message.conversation_id.label("conversation_id"),
            Message.content.label("content"),
            func.row_number().over(partition_by=Message.conversation_id, order_by=Message.id.desc()).label("rn"),
        )
        # 空正文的回答（停止时一个字都没生成、出错前没生成任何内容）不当预览：列表上显示一行空白不如显示上一句
        .filter(Message.conversation_id.in_(conversation_ids), MESSAGE_IS_LIVE, Message.content != "")
        .subquery()
    )
    rows = db.query(ranked.c.conversation_id, ranked.c.content).filter(ranked.c.rn == 1).all()
    out: dict[int, str] = {}
    for conversation_id, content in rows:
        text = " ".join((content or "").split())
        out[int(conversation_id)] = text[:limit] + ("…" if len(text) > limit else "")
    return out


def _serialize(db: Session, rows: list[Conversation]) -> list[dict]:
    """会话行 → 接口结构：消息数 / 最后一条消息预览用批量查询，对象名按类型各一次 IN 查询，不逐行查库。

    kind / target_id / target_name 是三种对话统一的归属口径（docs/17 §3.3）：前端按 kind 切页签、
    按 target_id 选对象，不需要知道哪个类型对应哪一列。原来的 agent_id / agent_name 已随之退休。
    """
    counts = message_counts(db, [c.id for c in rows])
    previews = last_message_previews(db, [c.id for c in rows])
    names = names_of(db, rows)
    return [{
        "id": c.id, "kind": c.kind, "target_id": getattr(c, TARGET_COLUMN[c.kind], None),
        "target_name": names.get((c.kind, getattr(c, TARGET_COLUMN[c.kind], None))),
        "title": c.title, "title_source": c.title_source, "summary": c.summary, "last_message_preview": previews.get(c.id),
        "pinned": c.pinned_at is not None, "pinned_at": c.pinned_at.isoformat() if c.pinned_at else None,
        "message_count": int(counts.get(c.id, 0)),
        "created_at": c.created_at.isoformat(), "updated_at": c.updated_at.isoformat(),
    } for c in rows]


def _tool_calls_for_display(tool_calls: list, full: bool) -> list:
    """工具调用记录按展示口径返回。库里的结果是按 STORE（8000）存的，历史接口默认只给 CHAT_TOOL_RESULT_MAX_CHARS，
    与实时 tool_result 事件、前端工具卡片同长，避免会话页把整份工具结果都拉下来；超出的标 truncated 与截断前长度。
    full=True 时返回库里那份（≤ STORE），只给平台人员排查用。"""
    limit = TOOL_RESULT_STORE_CHARS if full else settings.CHAT_TOOL_RESULT_MAX_CHARS
    rows = []
    for tc in tool_calls or []:
        item = dict(tc)
        result = item.get("result")
        if isinstance(result, str) and len(result) > limit:
            item["result"] = result[:limit]
            item["result_truncated"] = True
            item["result_chars"] = len(result)  # 截断前的长度（库里那份的长度，原始返回可能更长）
        rows.append(item)
    return rows


# 历史消息一次最多返回多少条。原来是"整段返回"，长会话（每条最多带 8000 字工具结果）
# 一次能返回几十 MB —— 页面会卡死，服务端也要把整份数据读进内存再序列化。
# 取最近 N 条而不是最早 N 条：打开会话要看的是最近的对话，往前翻是次要需求。
MESSAGES_MAX = 500

# 会话标题（docs/15 CH-11）：用户改名时去首尾空白后 1～100 字，超出的由路由层 422。
TITLE_MAX_LENGTH = 100

# 会话导出上限（docs/15 CH-11）：超过这个条数不导出，避免一次把超长会话整段读进内存再拼字符串。
EXPORT_MAX_MESSAGES = 2000


def list_messages(db: Session, conversation_id: int, caller: Caller, full_tool_results: bool = False,
                  full_allowed: bool = False, limit: int = MESSAGES_MAX) -> list[dict]:
    """取会话内最近 limit 条消息（按 ID 升序返回，即对话顺序），先校验会话归属。
    token_usage 随消息返回，刷新后历史消息仍能显示用量。
    工具结果按 PREVIEW 返回；full_tool_results 才给库里那份完整结果，full_allowed 由路由按调用方身份给出
    （admin / developer 的登录请求），先校验归属再判权限，不通过的不暴露会话是否存在。
    分享访客不走这里（会把工具入参与结果、引用的 kb_id / score、用量整包返回），用 share_service 的访客结构。

    **上限是必须的**：消息内容里带工具结果（每条最多 8000 字），无上限时打开一个长会话
    就是把几十 MB 拉进浏览器。取最近 N 条用"倒序取 N 再翻回来"，只扫索引不扫全表。"""
    get_owned_conversation(db, conversation_id, caller)
    if full_tool_results and not full_allowed:
        raise BizError(403, "只有 admin / developer 的登录请求可以查看完整工具结果")
    return serialize_messages(db, conversation_id, full_tool_results, limit)


def serialize_messages(db: Session, conversation_id: int, full_tool_results: bool = False, limit: int = MESSAGES_MAX,
                       include_superseded: bool = False) -> list[dict]:
    """会话消息 → 接口结构（**不做归属与权限判定**，由调用方先做完）。

    对话页（list_messages）与管理面的对话日志（conversation_log_service）共用这一份：
    同一条消息在两处的字段与截断口径必须一致，各写一份必然漂移。
    调用方负责：先确认有权看这个会话（归属 404 或角色 403），再决定 full_tool_results 是否放行。
    include_superseded：连被重新生成 / 编辑替换掉的消息一起返回（superseded_at 非空），只给管理面审阅用 ——
    审阅要能看到"使用者否定过哪个回答、改过哪句问题"；对话页只要有效消息。
    status / error：回答的结束状态与给使用者看的错误文案（docs/15 CH-06），failed 的回答也返回，界面显示"生成失败 + 重试"。
    """
    cap = max(1, min(limit, MESSAGES_MAX))
    query = db.query(Message).filter(Message.conversation_id == conversation_id) if include_superseded else live_messages(db, conversation_id)
    rows = list(reversed(query.order_by(Message.id.desc()).limit(cap).all()))
    feedbacks = feedback_map(db, [m.id for m in rows])
    attachments = chat_attachment_service.briefs_of(db, [m.id for m in rows if m.role == "user"])
    return [
        {
            "id": m.id,
            "role": m.role,
            "content": m.content,
            "attachments": attachments.get(m.id, []),  # 只有文件信息，不含解析出的正文（docs/15 CH-13）
            "tool_calls": _tool_calls_for_display(m.tool_calls, full_tool_results),
            "citations": m.citations,
            "token_usage": m.token_usage or None,
            # 思维链全文随历史返回：刷新后"思考过程"折叠行才能回放（空串归 None，前端按有无内容决定渲染）
            "reasoning": m.reasoning or None,
            # 助手回答的赞 / 踩（docs/15 CH-09）：一次 IN 查出整页，不在循环里逐条查库；user 消息恒为 None
            "feedback": feedbacks.get(m.id),
            "status": m.status,
            "error": m.error,
            "suggested_questions": m.suggested_questions or [],  # 追问建议（docs/15 CH-16）：没生成过也是空列表
            "superseded_at": m.superseded_at.isoformat() if m.superseded_at else None,
            "created_at": m.created_at.isoformat(),
        }
        for m in rows
    ]


def feedback_map(db: Session, message_ids: list[int]) -> dict[int, dict]:
    """一批消息的反馈，返回 {消息 id: {rating, reasons, comment}}；空集合不发查询。

    对话页消息列表与管理面对话日志共用，避免同一条回答在两处口径不一致。
    """
    if not message_ids:
        return {}
    rows = db.query(MessageFeedback).filter(MessageFeedback.message_id.in_(message_ids)).all()
    return {f.message_id: {"rating": f.rating, "reasons": f.reasons or [], "comment": f.comment} for f in rows}


def update_conversation(db: Session, conversation_id: int, caller: Caller, title: str | None = None,
                        pinned: bool | None = None) -> dict:
    """改会话标题 / 置顶（docs/15 CH-11）：归属校验与 GET 详情完全相同，不属于调用方 404。

    updated_at 显式写回自身：改标题、置顶不能把会话顶到"最近活跃"排序的最前面
    （默认排序键是 updated_at，列上的 onupdate 会把它刷新成 now()）。
    标题改过记 title_source=user；pinned=true 写当前时间，false 清空。
    """
    conv = get_owned_conversation(db, conversation_id, caller)
    values: dict = {"updated_at": Conversation.updated_at}
    if title is not None:
        values["title"] = title
        values["title_source"] = "user"
    if pinned is not None:
        values["pinned_at"] = func.now() if pinned else None
    # Query.update 会带上列默认值（updated_at 的 onupdate），这里必须显式给出当前列值把它压住。
    db.query(Conversation).filter(Conversation.id == conv.id).update(values, synchronize_session=False)
    db.commit()
    db.refresh(conv)
    return _serialize(db, [conv])[0]


def delete_conversation(db: Session, conversation_id: int, caller: Caller) -> None:
    """删除会话（消息与反馈随外键 CASCADE 级联删除），先校验会话归属。"""
    conv = get_owned_conversation(db, conversation_id, caller)
    db.delete(conv)
    db.commit()


def _doc_names(citations: list | None) -> list[str]:
    """回答引用的文档名（去重保序）：markdown 导出在正文后列一行，没有引用返回空列表。"""
    names: list[str] = []
    for item in citations or []:
        name = item.get("doc_name") if isinstance(item, dict) else None
        if name and name not in names:
            names.append(str(name))
    return names


def export_conversation(db: Session, conversation_id: int, caller: Caller, fmt: str = "markdown") -> dict:
    """导出单个会话（docs/15 CH-11）：归属校验与详情 / 消息接口同一个 Caller，别人的 404。

    超过 EXPORT_MAX_MESSAGES 条返回 400，不截断也不分批：导出的是整段对话，截断会误导使用者。
    返回 {content, media_type, filename, title}，Content-Disposition 由路由拼（中文名走 RFC 5987）。
    """
    conv = get_owned_conversation(db, conversation_id, caller)
    total = db.query(func.count(Message.id)).filter(Message.conversation_id == conv.id, MESSAGE_IS_LIVE).scalar() or 0
    if total > EXPORT_MAX_MESSAGES:
        raise BizError(400, f"会话消息超过 {EXPORT_MAX_MESSAGES} 条，无法导出")
    messages = live_messages(db, conv.id).order_by(Message.id.asc()).all()
    attachments = chat_attachment_service.briefs_of(db, [m.id for m in messages if m.role == "user"])
    title = conv.title or "未命名会话"
    conversation = _serialize(db, [conv])[0]
    if fmt == "json":
        payload = {
            "conversation": conversation,
            "messages": [{"role": m.role, "content": m.content, "attachments": attachments.get(m.id, []), "status": m.status, "error": m.error,
                          "created_at": m.created_at.isoformat(), "citations": m.citations or []} for m in messages],
        }
        return {"content": json.dumps(payload, ensure_ascii=False, indent=2), "media_type": "application/json; charset=utf-8",
                "filename": f"{title}.json", "title": title}
    target = conversation.get("target_name") or "-"
    lines = [f"# {title}", "", f"对话对象：{target} · 创建时间：{conv.created_at.isoformat()}", ""]
    for m in messages:
        role = "用户" if m.role == "user" else "助手"
        lines += [f"### {role} · {m.created_at.isoformat()}", ""]
        if m.id in attachments:
            lines += ["附件：" + "、".join(a["name"] for a in attachments[m.id]), ""]
        if m.content:
            lines += [m.content, ""]
        # 结束状态（docs/15 CH-06）写成引用行：导出的人能看出这段回答是半截的，而不是把半截当完整答案
        if m.status == "failed":
            lines += [f"> 生成失败：{m.error or '未知原因'}", ""]
        elif m.status == "cancelled":
            lines += ["> 已停止生成", ""]
        docs = _doc_names(m.citations)
        if m.role == "assistant" and docs:
            lines += ["引用文档：" + "、".join(docs), ""]
    return {"content": "\n".join(lines).rstrip() + "\n", "media_type": "text/markdown; charset=utf-8",
            "filename": f"{title}.md", "title": title}
