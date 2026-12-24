"""对话分类型的公共部分（docs/17 §3，P1）：三种对话共用一套会话归属、幂等回放与运行记录。

这里只放"三种类型完全一样"的逻辑：校验消息与调用方、取/建会话、落用户消息与运行记录、幂等回放。
各类型的差异（配置从哪来、怎么执行）在各自的 prepare_* / 执行器里，不写进本模块，
否则又会变成一个大函数里塞三种分支（docs/17 §9.1 的风险 1）。

会话的 kind 与归属列（agent_id / workflow_id / model_id）在建会话时一次写定，之后不可变：
续聊时既要校验归属，也要校验类型与目标一致——否则模型对话能接着写智能体会话。
"""
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import NamedTuple

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.core.exceptions import BizError
from app.db.models import ApiKey, Conversation, Message, Run
from app.services import chat_attachment_service, run_service
from app.services.conversation_service import KIND_AGENT, KIND_WORKFLOW, RUN_SOURCE_OF, TARGET_COLUMN, Caller, owns


class ReplayChat(NamedTuple):
    """同一会话里重复的 client_message_id：不落消息、不调模型，回放首次的结果（docs/15 3.7.1 幂等）。

    status 为 success 时带首次回答（message_id / content / citations / usage）；failed、cancelled 时带 error。
    三种对话共用这一种回放结构：它们都是一轮一条运行记录 + 一条回答消息，回放不需要按类型分叉。
    """

    conversation_id: int
    run_id: int | None
    status: str
    message_id: int | None = None
    content: str = ""
    citations: list | None = None
    usage: dict | None = None
    error: str | None = None
    user_message_id: int | None = None  # 首次落的那条用户消息（done 的 user_message_id 与正常一轮同口径）


@dataclass(frozen=True)
class PreparedTurn:
    """一轮对话写库的结果：会话、运行记录、这轮回答/执行要用的配置版本号（智能体与工作流对话各一个），
    以及各类型自己的执行参数（extra：工作流对话放已经算好的 inputs，执行时不再重算，
    避免"准备阶段算出的入参"和"实际传下去的入参"在两次计算之间产生分歧）。
    message 是这一轮实际要回答的问题：正常一轮就是请求里的消息；重新生成时是会话里那条原问题（以库为准）。
    执行器一律用它，不再用请求体里的 message。
    user_message_id 是这一轮问题那条用户消息的 id（正常一轮、编辑重答是新落的那条，重新生成是原问题），
    随 done / error 事件下发（docs/15 CH-06）：前端刚发出的问题据此拿到 id，才能就地编辑。"""

    conversation_id: int
    run_id: int
    agent_version: int | None = None
    extra: dict | None = None
    message: str = ""
    user_message_id: int | None = None


def target_of(conv: Conversation) -> int | None:
    """会话指向的对象 id（模型 / 智能体 / 工作流），按 kind 取对应列。"""
    return getattr(conv, TARGET_COLUMN[conv.kind], None)


def validate_message(message: str) -> None:
    """消息不能全是空白。长度与字符集由路由的请求体模型管（422），这里只做服务层的最后一道判定。"""
    if not message.strip():
        raise BizError(400, "消息不能为空")


def resume_conversation(db: Session, caller: Caller, conversation_id: int, kind: str, target_id: int,
                        missing_detail: str) -> Conversation:
    """续聊时取会话并校验三件事：属于该调用方、类型一致、指向的对象一致。

    三样都核对才返回，否则一律 404 —— 不区分"不属于你"与"不属于这个对象"，
    避免拿会话 id 探测别人的会话是否存在（与 conversation_service.get_owned_conversation 同一口径）。
    """
    conv = db.get(Conversation, conversation_id)
    if conv is None or not owns(conv, caller) or conv.kind != kind or target_of(conv) != target_id:
        raise BizError(404, missing_detail)
    return conv


def _replay_of(db: Session, conversation_id: int, client_message_id: str):
    """同一会话里这个 client_message_id 首次的结果；没发过返回 None。首次还在生成 → 409。

    幂等回放（docs/15 3.7.1）对三种对话一视同仁：模型对话与工作流对话也是"一轮一条运行记录 + 一条回答消息"，
    所以回放逻辑不需要按类型分叉。
    """
    first = db.query(Message).filter(Message.conversation_id == conversation_id, Message.client_message_id == client_message_id,
                                     Message.role == "user").first()
    if first is None:
        return None
    run = db.get(Run, first.run_id) if first.run_id else None
    if run is None:
        return ReplayChat(conversation_id, None, "failed", error="上次请求的运行记录已不存在，请换一个 client_message_id 重试",
                          user_message_id=first.id)
    if run.status not in run_service.FINAL_STATUSES:
        raise BizError(409, "该消息正在处理，请稍后用同一个 client_message_id 重试")
    # awaiting_review 也算"这轮已经答完"：工作流停在人工审核节点时运行记录不是终态（审批后还会继续），
    # 但对话这一轮已经结束、回答已经落库。当成"仍在生成"会让同一个 client_message_id 永远 409。
    if run.status in ("success", "awaiting_review"):
        answer = db.query(Message).filter(Message.run_id == run.id, Message.role == "assistant").first()
        return ReplayChat(conversation_id, run.id, "success", message_id=answer.id if answer else None,
                          content=answer.content if answer else "", citations=(answer.citations or []) if answer else [], usage=run.token_usage,
                          user_message_id=first.id)
    error = run.error or ("上次请求已中断（已生成的部分见会话消息）" if run.status == "cancelled" else "上次请求失败")
    return ReplayChat(conversation_id, run.id, run.status, error=f"{error}；如需重新生成请换一个 client_message_id",
                      user_message_id=first.id)


def _lock_conversation(db: Session, conversation: Conversation) -> None:
    """会话行加 FOR UPDATE，持有到调用方这次提交：同一会话的并发请求（连点、两个标签页、外部重试）在这里串行，
    后一个能看到前一个落下的用户消息与 running 运行（docs/15 CH-06"同一会话同时只允许一个生成"）。"""
    db.query(Conversation).filter(Conversation.id == conversation.id).with_for_update().one()


def _reject_if_generating(db: Session, conversation: Conversation, action: str) -> None:
    """会话里还有正在生成的运行 → 409。须在 _lock_conversation 之后调用，否则两个并发请求都会判成"空闲"。

    只看判定线之后开始的 running：更早的是进程被杀后没收尾的幽灵记录（docs/15 OP-10 的"卡住运行"），算进来会让这个会话
    永远发不出消息；判定线与工作台、卡住处置共用 run_service.stuck_cutoff。
    awaiting_review 的工作流运行不算"正在生成"：对话这一轮已经结束，审批在运行记录页完成。
    action 是拒绝文案里的动作（发送 / 重新生成 / 编辑）。
    """
    generating = db.query(Run.id).filter(Run.conversation_id == conversation.id, Run.status == "running",
                                         Run.started_at >= run_service.stuck_cutoff()).first()
    if generating is not None:
        raise BizError(409, f"该会话正在生成回复，请等它结束后再{action}")


def _supersede_from(db: Session, conversation: Conversation, first_id: int, now: datetime) -> None:
    """把会话里 id ≥ first_id 的有效消息打上失效时间（D-23 线性失效标记，行保留）。

    摘要边界（docs/06 第 4 节）：摘要覆盖到了被失效的消息（边界 ≥ first_id），就会引用已作废的内容，
    三列一起清掉，下一轮按需重新折叠。
    """
    db.query(Message).filter(Message.conversation_id == conversation.id, Message.id >= first_id,
                             Message.superseded_at.is_(None)).update({Message.superseded_at: now}, synchronize_session=False)
    if conversation.summary_upto_message_id is not None and conversation.summary_upto_message_id >= first_id:
        conversation.summary = None
        conversation.summary_upto_message_id = None
        conversation.summary_updated_at = None


def open_turn(db: Session, caller: Caller, kind: str, target_id: int, message: str,
              conversation_id: int | None = None, client_message_id: str | None = None, *, missing_detail: str,
              run_type: str, input_data: dict, model_id: int | None = None, agent_version: int | None = None,
              workflow_version: int | None = None, extra: dict | None = None, api_key: ApiKey | None = None,
              attachment_ids: list[int] | None = None):
    """取/建会话、落用户消息与运行记录，返回 (PreparedTurn, None) 或 (None, ReplayChat)。

    调用前各类型已经做完自己的校验（智能体的发布状态、模型是否可用、工作流的图与入参），
    所以这里只处理"会话与运行记录"这部分，不重复判定业务可用性。
    所有拒绝都发生在写库之前；用户消息与运行记录同一次提交，幂等回放才能靠这条关联找回首次结果。
    续聊时同一会话同时只允许一个生成（docs/15 CH-06，2026-12-14 起）：上一轮还在生成时 409。
    顺序是"加锁 → 幂等回放 → 判忙"：重试同一个 client_message_id 时给更具体的"该消息正在处理"，而不是笼统的"会话正忙"。
    attachment_ids：随这条消息发送的附件（docs/15 CH-13，只有智能体对话会传），不属于本人或已用过 400，与消息同一次提交绑定。
    """
    validate_message(message)
    conversation = None
    if conversation_id:
        conversation = resume_conversation(db, caller, conversation_id, kind, target_id, missing_detail)
        _lock_conversation(db, conversation)
        if client_message_id:
            replay = _replay_of(db, conversation.id, client_message_id)
            if replay is not None:
                db.rollback()  # 回放不写库，放掉会话行锁
                return None, replay
        _reject_if_generating(db, conversation, "发送")
    # 放在幂等回放之后：重试同一条消息时附件已经绑定过了，先校验会把正常的重试拒成"附件已发送"
    attachments = chat_attachment_service.check_sendable(db, caller.user_id, attachment_ids or [])
    if attachments:
        input_data = {**input_data, "attachments": attachments}
    if conversation is None:
        title = message.strip()[:settings.CHAT_TITLE_MAX_LEN] or "新对话"  # 先取首条消息开头；开了自动标题时，首轮答完由 chat_extras 换成概括性的
        conversation = Conversation(kind=kind, user_id=caller.user_id, title=title, channel=caller.channel,
                                    api_key_id=caller.api_key_id, end_user=caller.end_user, share_id=caller.share_id,
                                    **{TARGET_COLUMN[kind]: target_id})
        db.add(conversation)
        db.flush()  # 只取 id、不提交：会话与首条消息、附件绑定、运行记录同一次提交，中途被拒不会留下空会话

    # 会话列表按 updated_at 倒序（"最近活跃在前"），而 TimestampMixin 的 onupdate 只在**会话行被 UPDATE**
    # 时才刷新 —— 只插消息不会碰会话行，于是老会话继续聊也不会上浮，刷新后仍沉在列表底部。
    # 这是三个对话渠道（智能体 / 模型 / 工作流）与分享访客的共同入口，收口在这里改一次即可；
    # 显式写时间而不是依赖 onupdate，是因为同一次事务里会话行确实被 UPDATE 了，onupdate 也会跟着生效，
    # 两者写同一个值，不冲突。
    conversation.updated_at = datetime.now(timezone.utc)

    user_message = Message(conversation_id=conversation.id, role="user", content=message, client_message_id=client_message_id)
    db.add(user_message)
    try:
        db.flush()  # 先撞部分唯一索引：并发的同一条 client_message_id 在这里失败，不会先建出运行记录
    except IntegrityError:
        db.rollback()
        replay = _replay_of(db, conversation.id, client_message_id) if client_message_id else None
        if replay is None:
            raise
        return None, replay
    chat_attachment_service.bind(db, caller.user_id, attachment_ids or [], conversation.id, user_message.id)
    run = run_service.create_run(
        db, run_type, caller.user_id, agent_id=target_id if kind == KIND_AGENT else None,
        workflow_id=target_id if kind == KIND_WORKFLOW else None, model_id=model_id, conversation_id=conversation.id,
        input_data=input_data, source=RUN_SOURCE_OF[caller.channel], api_key_id=caller.api_key_id,
        share_id=caller.share_id, agent_version=agent_version, workflow_version=workflow_version, commit=False,
    )
    user_message.run_id = run.id
    db.commit()
    return PreparedTurn(conversation.id, run.id, agent_version, extra, message, user_message.id), None


def open_regenerate_turn(db: Session, caller: Caller, kind: str, target_id: int, conversation_id: int, message: str, *,
                         missing_detail: str, run_type: str, model_id: int | None = None,
                         agent_version: int | None = None) -> PreparedTurn:
    """重新生成最后一轮（docs/15 CH-06，D-23 线性失效标记）：不新增用户消息，
    把"最后一条有效用户消息"之后的有效回答打上失效时间，再基于这条原问题重答。返回 PreparedTurn（message 为原问题）。

    以"最后一条用户消息"为锚而不是以某条回答的 id 为锚：上一轮失败或被停止时同样能重答，且都不会再存一遍问题。

    拒绝都在写库之前：
    - 会话不属于调用方 / 类型或对象不一致 → 404（与续聊同一口径）；
    - 会话里还有 running 的运行（另一个标签页正在生成、或连点了两次）→ 409；
    - 会话里没有用户消息 → 400；
    - 请求里的 message 与最后一条有效用户消息不一致 → 409：说明前端看到的不是最新状态（别处已经接着聊了），
      按它重答会重答错那一轮，让使用者刷新后再试。
    """
    conversation = resume_conversation(db, caller, conversation_id, kind, target_id, missing_detail)
    _lock_conversation(db, conversation)
    _reject_if_generating(db, conversation, "重新生成")
    question = (db.query(Message)
                .filter(Message.conversation_id == conversation.id, Message.role == "user", Message.superseded_at.is_(None))
                .order_by(Message.id.desc()).first())
    if question is None:
        raise BizError(400, "会话里没有可以重新回答的问题")
    if question.content != message:
        raise BizError(409, "会话已有更新的消息，请刷新后再重新生成")

    now = datetime.now(timezone.utc)
    _supersede_from(db, conversation, question.id + 1, now)  # 只失效这条问题之后的消息，问题本身保留
    conversation.updated_at = now  # 与 open_turn 同口径：重答也算会话有新动静，列表上浮
    run = run_service.create_run(
        db, run_type, caller.user_id, agent_id=target_id if kind == KIND_AGENT else None, model_id=model_id,
        conversation_id=conversation.id, input_data={"message": question.content, "regenerate": True},
        source=RUN_SOURCE_OF[caller.channel], api_key_id=caller.api_key_id, share_id=caller.share_id,
        agent_version=agent_version, commit=False,
    )
    db.commit()
    return PreparedTurn(conversation.id, run.id, agent_version, None, question.content, question.id)


def open_edit_turn(db: Session, caller: Caller, kind: str, target_id: int, conversation_id: int, edit_message_id: int,
                   message: str, *, missing_detail: str, run_type: str, model_id: int | None = None,
                   agent_version: int | None = None) -> PreparedTurn:
    """编辑某个问题后重答（docs/15 CH-06，D-23 线性失效标记）：被编辑的那条用户消息和它之后的有效消息全部打失效标记，
    再落一条新的用户消息（内容为编辑后的 message）并重答。返回 PreparedTurn（message、user_message_id 都是新问题的）。

    可以编辑任意一条有效的用户消息，不限最后一条：之后的对话是基于旧问题展开的，一并失效（不做分支树）。
    会话标题不跟着改：标题取的是首条消息开头，使用者改过名的更不能动。

    拒绝都在写库之前：消息全空白 400；会话归属 / 类型 / 对象不一致 404；会话正在生成 409；
    edit_message_id 不是本会话的用户消息 404（不区分"不存在"与"不是用户消息"，避免拿 id 探测别的会话）；
    那条消息已被替换（别处已经编辑过或重新生成过它之前的轮次）409，让使用者刷新后再改。
    """
    validate_message(message)
    conversation = resume_conversation(db, caller, conversation_id, kind, target_id, missing_detail)
    _lock_conversation(db, conversation)
    _reject_if_generating(db, conversation, "编辑")
    original = db.get(Message, edit_message_id)
    if original is None or original.conversation_id != conversation.id or original.role != "user":
        raise BizError(404, "要编辑的消息不存在")
    if original.superseded_at is not None:
        raise BizError(409, "这条消息已被替换，请刷新后再编辑")

    now = datetime.now(timezone.utc)
    _supersede_from(db, conversation, original.id, now)
    conversation.updated_at = now
    user_message = Message(conversation_id=conversation.id, role="user", content=message)
    db.add(user_message)
    db.flush()
    chat_attachment_service.copy_to_message(db, original.id, conversation.id, user_message.id)  # 改的是问法，附件沿用原来的
    run = run_service.create_run(
        db, run_type, caller.user_id, agent_id=target_id if kind == KIND_AGENT else None, model_id=model_id,
        conversation_id=conversation.id, input_data={"message": message, "edit_message_id": original.id},
        source=RUN_SOURCE_OF[caller.channel], api_key_id=caller.api_key_id, share_id=caller.share_id,
        agent_version=agent_version, commit=False,
    )
    user_message.run_id = run.id
    db.commit()
    return PreparedTurn(conversation.id, run.id, agent_version, None, message, user_message.id)
