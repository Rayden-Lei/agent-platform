import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from app.config import settings
from app.core.exceptions import BizError
from app.db.models import Agent, ApiKey, Conversation, KnowledgeBase, Message, ModelConfig, Run, Tool
from app.db.session import SessionLocal, rows_to_dict
from app.model_gateway import breaker
from app.model_gateway.gateway import ModelCall, build_llm, guarded_invoke
from app.runtime import chat_trace
from app.runtime.agent_config import AgentRunConfig, load_version_config, resolve_live_config, run_config_from_snapshot, snapshot_of, usable_model
from app.runtime.fallback import fallback_call_of
from app.runtime.retrieval import EMPTY_RETRIEVAL, kb_context_block, retrieve_all
from app.runtime.skills import enabled_skills, skills_block
from app.schemas import AgentIn
from app.services import agent_service, api_key_service, chat_attachment_service, chat_turn, conversation_service, model_service, run_service
from app.tools.builtin import is_external
from app.tools.langchain_tools import build_tools

logger = logging.getLogger(__name__)


@dataclass
class ChatContext:
    """一次对话的完整上下文：模型配置（熔断按它计数）、LLM、工具、系统提示（含 RAG 引用）、多轮历史消息。"""

    model: ModelConfig
    llm: Any
    tools: list
    system_prompt: str
    citations: list
    history_messages: list
    acl_rejected: int = 0
    rerank_mode: str | None = None  # 本轮检索实际用的重排后端（model / lexical），写进审计
    # 本轮绑定了、但当前检索不了的库：[{kb_id, kb_name, reason}]（向量模型被停用/删除、维度不受支持）。
    # 不下发这个字段的话，用户看到"回答里没有引用"分不清是库里确实没内容、还是库坏了（docs/09 已知问题）。
    kb_unsearchable: list = field(default_factory=list)
    summary_pending: bool = False  # 待折叠消息已攒够一批：响应结束后在后台刷新会话摘要，不占用本轮首字节
    trace: list = field(default_factory=list)  # 装配阶段的调用链步骤（改写、检索），只有调试才收集
    retrieval_ms: int = 0
    # 本轮是否检索过知识库（智能体绑了知识库）：没绑的对话不写 rag_retrieve 审计（docs/15 OP-18 降噪）
    kb_searched: bool = False
    # 备用模型（docs/15 RS-03）：None 即不切换。模型对话不带它 —— 那是"试这个模型"的入口，换一个答就失去意义了
    fallback: ModelCall | None = None
    # 切换之后：model / llm 已换成备用的，这里记原本该用的那个模型的 id
    fallback_from_model_id: int | None = None
    # 智能体的对话设置（docs/15 AG-08）：最多几轮工具、带几条历史；None = 跟随全局。后台折叠摘要要用同一个条数，否则边界对不上
    max_tool_rounds: int | None = None
    history_limit: int | None = None

    @property
    def history_count(self) -> int:
        """这一轮带几条历史原文；0 是有效值（每个问题单独回答），不能用 or 兜。"""
        return settings.CHAT_HISTORY_MAX_MESSAGES if self.history_limit is None else self.history_limit

    def switch_to_fallback(self) -> None:
        """改用备用模型：之后的计费、调用链、摘要都按实际回答的模型算。"""
        assert self.fallback is not None  # 只在配了备用时调用
        self.fallback_from_model_id = self.model.id
        self.model, self.llm, self.fallback = self.fallback.model, self.fallback.llm, None


def _user_content(text: str, attachment_block: str | None) -> str:
    """用户消息的正文：带附件时资料块在前、问题在后（长资料放前面，模型更不容易漏掉最后的问题）。"""
    return f"{attachment_block}\n\n{text}" if attachment_block else text


def _history_to_messages(rows: list, attachments: dict[int, str] | None = None) -> list:
    """DB 历史行 → langchain 消息列表（仅取 user/assistant）。attachments 是 {用户消息 id: 附件资料块}（docs/15 CH-13）。"""
    msgs = []
    for h in rows:
        if h.role == "user":
            msgs.append(HumanMessage(content=_user_content(h.content, (attachments or {}).get(h.id))))
        elif h.role == "assistant":
            msgs.append(AIMessage(content=h.content))
    return msgs


# 摘要失败时待折叠消息退回原文注入的字符上限：摘要不可用也要保证注入的 token 有界
SUMMARY_FALLBACK_CHARS = 2000


def _plain_text(messages: list) -> str:
    return "\n".join(f"{m.type}: {m.content}" for m in messages)


def _summarize_history(model: ModelConfig, llm: Any, previous_summary: str, pending: list) -> str | None:
    """用 LLM 把"旧摘要 + 待折叠消息"压成一段新摘要；失败或为空返回 None，由调用方决定降级方式。

    熔断打开期间 guarded_invoke 直接抛 503，这里同样走降级不对外报错；失败照常计入该模型的连续失败。
    """
    prompt = (
        "你是对话摘要助手。请把下面的历史对话压缩成一段不超过 150 字的摘要，"
        "只保留用户目标、关键事实和已确认结论，不要编造信息。\n\n"
    )
    if previous_summary:
        prompt += "【更早对话的已有摘要】\n" + previous_summary + "\n\n【需要并入摘要的新对话】\n"
    prompt += _plain_text(pending)
    try:
        resp = guarded_invoke(model, llm, prompt, purpose="summary")
        summary = (resp.content or "").strip() if resp else ""
    except Exception as e:
        # 摘要失败不影响对话，但这批历史会退化为字符截断，质量下降，必须能看见
        logger.warning("历史摘要生成失败，本轮待折叠消息退回字符截断：%s", e)
        return None
    return summary or None


def _split_history(conversation: Conversation, rows: list, max_messages: int) -> tuple[list, list, str]:
    """把会话消息切成 (待折叠的更早消息, 最近 max_messages 条, 已折叠摘要文本)。

    更早消息里 id 大于 summary_upto_message_id 的是"待折叠"（还没并进摘要）。
    """
    if len(rows) <= max_messages:
        return [], rows, conversation.summary or ""
    older_rows, recent_rows = rows[:-max_messages], rows[-max_messages:]
    upto = conversation.summary_upto_message_id or 0
    return [r for r in older_rows if r.id > upto], recent_rows, conversation.summary or ""


def _build_history_messages(conversation: Conversation, rows: list, max_messages: int,
                            attachments: dict[int, str] | None = None, *, strict: bool = False) -> tuple[list, bool]:
    """有界历史（FR-031）：保留最近 max_messages 条原文，更早的用会话上持久化的摘要代替。返回 (消息列表, 是否需要后台刷新摘要)。

    本函数不调用模型（2026-09-06 起）：摘要生成是一次完整的模型调用，放在请求路径上会让首字节多等好几秒。
    待折叠消息不足一批时按原文注入；攒够 CHAT_SUMMARY_BATCH_MESSAGES 条时本轮先注入截断原文，
    并返回 summary_pending=True，由对话路由在响应结束后调用 refresh_conversation_summary 在后台压缩落库，下一轮生效。
    注入顺序：[摘要] + 未折叠的更早消息原文 + 最近 max_messages 条。
    附件只跟着最近 max_messages 条里的用户消息走，更早的不再带（摘要里会留下结论）。

    strict：条数是智能体自己设的（docs/15 AG-08），说几条就是几条 —— 待折叠的更早消息不再按原文补进去，只带摘要；
    设成 0 时连摘要也不带、也不生成，每个问题单独回答。
    """
    if max_messages == 0:
        return [], False
    pending_rows, recent_rows, summary = _split_history(conversation, rows, max_messages)
    pending = [] if strict else _history_to_messages(pending_rows)
    needs_refresh = len(pending_rows) >= settings.CHAT_SUMMARY_BATCH_MESSAGES
    if needs_refresh and not strict:
        pending = [SystemMessage(content="以下是更早对话的原文节选（摘要更新中，已截断）：\n" + _plain_text(pending)[:SUMMARY_FALLBACK_CHARS])]
    messages = [SystemMessage(content="以下是更早对话的摘要（非逐字历史）：\n" + summary)] if summary else []
    return messages + pending + _history_to_messages(recent_rows, attachments), needs_refresh


def refresh_conversation_summary(db: Session, model: ModelConfig, llm: Any, conversation: Conversation, max_messages: int | None = None) -> bool:
    """把攒够一批的待折叠消息并进会话摘要并落库。返回是否更新了摘要。

    配置了系统任务模型且它可用时用它做摘要，否则用智能体自己的模型（docs/15 RS-02）；
    一次调用只读一次默认配置，失败按摘要原有语义降级，不换模型重试。
    失败时旧摘要与边界不动（下一轮再试），截断文本不当摘要落库。既可由对话路由在响应后异步调用，也可直接调用（测试）。
    """
    max_messages = max_messages or settings.CHAT_HISTORY_MAX_MESSAGES
    # 只折叠进上下文的消息：被替换掉的、失败的、空正文的回答不进摘要（docs/15 CH-06），与上下文装配同一口径
    rows = conversation_service.context_messages(db, conversation.id).order_by(Message.id).all()
    pending_rows, _, summary = _split_history(conversation, rows, max_messages)
    if len(pending_rows) < settings.CHAT_SUMMARY_BATCH_MESSAGES:
        return False
    task_model = model_service.system_task_model(db)
    if task_model is not None:
        model, llm = task_model, build_llm(task_model)
    new_summary = _summarize_history(model, llm, summary, _history_to_messages(pending_rows))
    if not new_summary:
        return False
    conversation.summary = new_summary
    conversation.summary_upto_message_id = pending_rows[-1].id
    conversation.summary_updated_at = datetime.now(timezone.utc)
    db.commit()
    return True


# 后台摘要刷新的并发闸门：每个会话结束后都会起一个线程调一次模型，
# 不设上限时高并发对话会把线程数、数据库连接数、上游并发三者一起拉爆
# （上游限流之后又反过来拖慢所有人的首字节）。
# 用信号量把"同时跑几个摘要"钉死在个位数：抢不到的直接跳过这一轮，
# 下一轮对话攒够批次还会再触发，摘要晚一轮不影响正确性。
_SUMMARY_SLOTS = threading.Semaphore(4)


def schedule_summary_refresh(model_id: int, conversation_id: int, max_messages: int | None = None) -> threading.Thread | None:
    """响应结束后在后台线程刷新摘要：自己开会话，失败只记日志。返回线程对象便于测试等待。
    max_messages 是这个智能体带几条历史（没单独设为 None，跟随全局），与装配上下文时用的必须是同一个数。

    并发受 _SUMMARY_SLOTS 限制：抢不到槽位就跳过本轮（返回 None），
    下一条消息进来时还会再试 —— 摘要不是实时功能，晚一轮完全可接受。
    """
    if not _SUMMARY_SLOTS.acquire(blocking=False):
        logger.info("跳过本轮摘要刷新（后台并发已满）conversation_id=%s", conversation_id)
        return None

    def _run():
        db = SessionLocal()
        try:
            model = db.get(ModelConfig, model_id)
            conversation = db.get(Conversation, conversation_id)
            if model is None or conversation is None:
                return
            refresh_conversation_summary(db, model, build_llm(model), conversation, max_messages)
        except Exception:
            logger.exception("后台刷新会话摘要失败 conversation_id=%s", conversation_id)
        finally:
            db.close()
            _SUMMARY_SLOTS.release()

    thread = threading.Thread(target=_run, name=f"summary-{conversation_id}", daemon=True)
    thread.start()
    return thread


def _rewrite_queries(model: ModelConfig, llm: Any, message_text: str) -> list[str]:
    """LLM 改写查询：生成多个利于检索的子查询（覆盖同义词/不同角度）。

    超时或失败时退回原查询，保证检索总能快速执行、不卡对话。
    熔断打开期间同样退回原查询不对外报错；本地超时也计入该模型的连续失败（上游异常由 guarded_invoke 记录）。
    """
    prompt = (
        "你是检索查询改写助手。把用户问题改写成 3 个更利于向量检索的查询短语，"
        "每个一行，尽量覆盖同义词和不同角度，只输出查询短语本身，不要编号、不要解释：\n\n"
        + message_text
    )

    def _invoke():
        return guarded_invoke(model, llm, prompt, purpose="rewrite")

    from concurrent.futures import ThreadPoolExecutor
    from concurrent.futures import TimeoutError as FutureTimeoutError

    # 不能用 with：ThreadPoolExecutor 退出时会 shutdown(wait=True)，
    # 超时后仍要等那次慢调用返回，超时保护形同虚设（实测把对话首字节拖到 55 秒）。
    # 这里显式 shutdown(wait=False)，超时即放弃，慢调用在后台线程自行结束。
    executor = ThreadPoolExecutor(max_workers=1)
    try:
        resp = executor.submit(_invoke).result(timeout=settings.RAG_QUERY_REWRITE_TIMEOUT_SECONDS)
        lines = [l.strip() for l in (resp.content or "").split("\n") if l.strip()]
        queries = [q.lstrip("1234567890.-)（） ").strip() for q in lines[:3]]
        queries = [q for q in queries if q]
    except Exception as e:
        # 超时或模型故障：退回原查询，检索仍可用但召回面变窄
        logger.warning("检索查询改写失败，使用原查询：%s: %s", type(e).__name__, e)
        if isinstance(e, FutureTimeoutError):
            # 本地超时时上游调用还在后台线程里跑，guarded_invoke 记不到这次"失败"，这里补记
            breaker.record_failure(model.id, model.name, e)
        queries = []
    finally:
        executor.shutdown(wait=False)
    return queries or [message_text]


def _queries_for(model: ModelConfig, llm: Any, message_text: str, task_model: ModelConfig | None = None) -> list[str]:
    """检索用的查询集合：默认只用原问题；开启 RAG_QUERY_REWRITE_ENABLED 才让模型改写（多一次模型调用）。
    task_model 是系统任务模型（配置了才传）：改写用它，与摘要走同一口径；调用失败仍按原查询降级。"""
    if not settings.RAG_QUERY_REWRITE_ENABLED:
        return [message_text]
    if task_model is not None:
        return _rewrite_queries(task_model, build_llm(task_model), message_text)
    return _rewrite_queries(model, llm, message_text)


# 多库检索与合并（retrieve_all）、参考片段 / 零命中约束（kb_context_block）、技能进系统提示（skills_block）
# 2026-12-06 下沉到 app/runtime/：工作流智能体节点要与对话装配出同一份上下文，而 workflow/ 不能导入 services/。


# 幂等回放与会话/运行记录的开立已经下沉到 chat_turn（三种对话共用），这里转出旧名字，
# 调用方（路由、分享访客、测试）不需要改 import 路径
ReplayChat = chat_turn.ReplayChat
PreparedChat = chat_turn.PreparedTurn


def prepare_chat(db: Session, caller: conversation_service.Caller, agent_id: int, message: str, conversation_id: int | None = None,
                 client_message_id: str | None = None, api_key: ApiKey | None = None, regenerate: bool = False,
                 edit_message_id: int | None = None, attachment_ids: list[int] | None = None) -> PreparedChat | ReplayChat:
    """校验消息、智能体与会话，获取/新建会话，落用户消息与运行记录。

    所有拒绝都发生在写库之前：消息全是空白 400、API Key 的作用域里没有该智能体 403、
    智能体不存在 404 / 未发布或已下线 403、会话不属于该调用方或不属于该智能体 404。长度与字符集由路由的 ChatIn 管（422）；
    登录请求带 end_user 的 400 在构造 caller 时（conversation_service.caller_for）。
    caller 决定会话通道与归属（docs/15 3.7.1 / 3.6）：新会话按它的五项写入，续聊须五项一致；运行记录的来源按通道
    （ui → chat、api → api_key 并记 api_key_id、share → share 并记 share_id），user_id 同会话。
    api_key 只用于作用域判定（docs/15 3.7.1，2026-10-05 前 Key 能调归属人能调的任意已发布智能体）。
    幂等：续聊时带了会话里已出现过的 client_message_id，返回 ReplayChat（不落消息、不调模型）；
    首轮（不带 conversation_id）不在幂等范围内。并发的同一条撞上部分唯一索引时按"首次仍在生成"409。
    配置读线上版本（草稿与线上分离，FR-039）：运行记录的 model_id 与 agent_version 都取线上快照，不取草稿行。
    regenerate=True：重新生成最后一轮，不新增用户消息、旧回答打失效标记（docs/15 CH-06，规则见 chat_turn.open_regenerate_turn）；
    edit_message_id：编辑这条问题后重答，它和之后的消息打失效标记（规则见 chat_turn.open_edit_turn）。
    两者都用当前线上版本（与续聊一致）；conversation_id 必须有值、两者互斥、不能带 client_message_id，由路由的请求体校验（422）。
    attachment_ids：随消息发送的附件（docs/15 CH-13）。只有登录用户的界面对话能带（API Key 400），线上版本没开文件上传 400；
    重新生成沿用原问题的附件、编辑重答把原问题的附件带到新问题上，两者都不接受 attachment_ids（路由 422）。
    """
    chat_turn.validate_message(message)
    api_key_service.check_agent_scope(api_key, agent_id)
    live = resolve_live_config(db, agent_id)
    if attachment_ids:
        if caller.channel != conversation_service.CHANNEL_UI:
            raise BizError(400, "只有登录后的对话可以带附件")
        chat_attachment_service.require_enabled(live.chat_config)
    # 线上对话用的必定是某个发布版本（resolve_live_config 带版本号），为 None 只出现在装配页调试，那条路不走本函数
    agent_version = live.version
    assert agent_version is not None
    if regenerate or edit_message_id is not None:
        assert conversation_id is not None  # 请求体已校验；这里把"非 None"带给检查器
        if edit_message_id is not None:
            return chat_turn.open_edit_turn(
                db, caller, conversation_service.KIND_AGENT, agent_id, conversation_id, edit_message_id, message,
                missing_detail="会话不存在或不属于该智能体", run_type="chat", model_id=live.model_id, agent_version=agent_version,
            )
        return chat_turn.open_regenerate_turn(
            db, caller, conversation_service.KIND_AGENT, agent_id, conversation_id, message,
            missing_detail="会话不存在或不属于该智能体", run_type="chat", model_id=live.model_id, agent_version=agent_version,
        )
    # 会话与运行记录的开立三种对话完全一样（归属五项、幂等回放、用户消息与运行记录同一次提交），
    # 已经下沉到 chat_turn.open_turn；这里只负责智能体特有的校验与"记哪个版本、哪个模型"
    prepared, replay = chat_turn.open_turn(
        db, caller, conversation_service.KIND_AGENT, agent_id, message, conversation_id, client_message_id,
        missing_detail="会话不存在或不属于该智能体", run_type="chat",
        input_data={"message": message}, model_id=live.model_id, agent_version=agent_version, attachment_ids=attachment_ids,
    )
    if replay is not None:
        return replay
    # open_turn 的返回是"二选一"：(PreparedTurn, None) 或 (None, ReplayChat)。回放已在上一条分支返回，
    # 走到这里 prepared 必定有值；检查器推不出这个关系，按路由里同一个口径断言一次。
    assert prepared is not None
    return prepared


def _context_from_config(db: Session, cfg: AgentRunConfig, message_text: str, role: str | None, trace: bool = False,
                         kb_scope: list | None = None, allow_http_tools: bool = True,
                         run_id: int | None = None, source: str = "chat") -> ChatContext:
    """按一份智能体配置装配 LLM、工具与检索（含 RAG 引用，带权限过滤 + 证据绑定），历史消息由调用方补。
    线上对话与装配页调试共用；trace=True 时查知识库名称并记下改写步骤，给调用链用（线上省掉这次查询）。
    kb_scope：API Key 对话时传 Key 的 kb_ids，检索只放行公开库与范围内且归属人可见的库（docs/15 3.7.1）。
    allow_http_tools=False 时不装配绑定的外部工具（HTTP、MCP 与会联网的内置工具都在其中；分享访客默认如此，
    docs/15 3.6 与 docs/17 §5.3 第 6 条），不联网的内置工具照常可用。
    run_id / source 传给工具的执行闸门（docs/16 P3a），决定被拒时能追到哪一轮、哪个来源。"""
    model = usable_model(db, cfg.model_id)
    llm = build_llm(model, cfg.params)  # 智能体参数覆盖模型默认（FR-042）
    bound_tools = db.query(Tool).filter(Tool.id.in_(cfg.tool_ids)).all() if cfg.tool_ids else []
    tool_dbs = [t for t in bound_tools if allow_http_tools or not is_external(t)]
    # 技能（docs/17 §4）：按 skill_ids 现查 skills 表，正文不进快照，改技能立刻对线上生效
    skills = enabled_skills(db, cfg.skill_ids)
    tools = build_tools(tool_dbs, source=source, agent_id=cfg.agent_id, run_id=run_id, skills=skills)

    kb_context = ""
    retrieval = EMPTY_RETRIEVAL
    steps: list = []
    started = time.perf_counter()
    if cfg.kb_ids:
        clock = chat_trace.Clock()
        task_model = model_service.system_task_model(db) if settings.RAG_QUERY_REWRITE_ENABLED else None
        queries = _queries_for(model, llm, message_text, task_model)
        if trace and settings.RAG_QUERY_REWRITE_ENABLED:
            steps.append(chat_trace.make_step("rewrite", "查询改写", clock, input={"message": message_text}, output=queries))
        kb_names = rows_to_dict(db.query(KnowledgeBase.id, KnowledgeBase.name).filter(KnowledgeBase.id.in_(cfg.kb_ids)).all()) if trace else None
        retrieval = retrieve_all(cfg.kb_ids, queries, role, kb_names, kb_scope)
        steps.extend(retrieval.steps)
        if retrieval.kb_unsearchable and not kb_names:
            # 线上对话不查库名（trace 关闭时 kb_names 为空，省一次查询）。真出现检索不了的库时补一次 IN 查询，
            # 让用户看到库名而不是"知识库 #12"；没有不可检索的库时一个查询都不多发。
            names = rows_to_dict(db.query(KnowledgeBase.id, KnowledgeBase.name).filter(
                KnowledgeBase.id.in_([e["kb_id"] for e in retrieval.kb_unsearchable])).all())
            for entry in retrieval.kb_unsearchable:
                entry["kb_name"] = names.get(entry["kb_id"]) or entry["kb_name"]
        # 有命中给编号片段与引用约束；零命中给"未命中"约束（D-20：照常调模型，但依赖知识库的问题不得编造）
        kb_context = kb_context_block(retrieval.citations)
    retrieval_ms = int((time.perf_counter() - started) * 1000)
    # 技能分两段进系统提示：always_on 的正文常驻（每轮都要的规则），其余只进目录等模型按需加载
    system_prompt = cfg.system_prompt + skills_block(skills) + (("\n\n" + kb_context) if kb_context else "")
    return ChatContext(model=model, llm=llm, tools=tools, system_prompt=system_prompt, citations=retrieval.citations, history_messages=[],
                       acl_rejected=retrieval.acl_rejected, rerank_mode=retrieval.rerank_mode, kb_unsearchable=retrieval.kb_unsearchable,
                       trace=steps if trace else [], retrieval_ms=retrieval_ms, kb_searched=bool(cfg.kb_ids),
                       fallback=fallback_call_of(db, model, cfg.params),
                       max_tool_rounds=cfg.max_tool_rounds, history_limit=cfg.chat_config["history_messages"])


def build_chat_context(db: Session, agent_id: int, message_text: str, conversation_id: int, role: str | None = None,
                       agent_version: int | None = None, kb_scope: list | None = None, allow_http_tools: bool = True,
                       run_id: int | None = None, source: str = "chat") -> ChatContext:
    """构建线上对话的上下文：配置取 agent_version 指定的发布版本（对话执行器传 prepare_chat 定好的版本），
    不传时取当前线上版本；历史取会话里的消息（最近 N 条原文 + 更早的持久化摘要）。
    kb_scope、allow_http_tools、run_id、source 见 _context_from_config。"""
    cfg = load_version_config(db, agent_id, agent_version) if agent_version is not None else resolve_live_config(db, agent_id)
    ctx = _context_from_config(db, cfg, message_text, role, kb_scope=kb_scope, allow_http_tools=allow_http_tools,
                               run_id=run_id, source=source)

    conversation = db.get(Conversation, conversation_id)
    if conversation is None:
        # 会话必须存在（历史摘要挂在它上面）；不存在说明传入的 id 有问题，按 404 处理，
        # 与 prepare_chat 里"会话不存在或不属于该智能体"的口径一致。
        raise BizError(404, "会话不存在")
    # 被替换掉的、失败的、空正文的回答不喂给模型（docs/15 CH-06，口径见 conversation_service.context_messages）
    history = conversation_service.context_messages(db, conversation_id).order_by(Message.id).all()
    # prepare_chat 已把本轮用户消息落库（重新生成时是原问题），历史里的最后一行就是它；不剔除会让模型收到两条相同的用户消息
    question_id = None
    if history and history[-1].role == "user" and history[-1].content == message_text:
        question_id = history[-1].id
        history = history[:-1]
    recent = history[-ctx.history_count:] if ctx.history_count else []  # [-0:] 取到的是全部而不是零条，0 要单独写
    asked = [m.id for m in recent if m.role == "user"] + ([question_id] if question_id else [])
    attachments = chat_attachment_service.context_blocks(db, asked, ctx.model.context_window)
    lc_messages, summary_pending = _build_history_messages(conversation, history, ctx.history_count, attachments,
                                                           strict=ctx.history_limit is not None)
    lc_messages.append(HumanMessage(content=_user_content(message_text, attachments.get(question_id) if question_id else None)))
    ctx.history_messages, ctx.summary_pending = lc_messages, summary_pending
    logger.info("对话上下文就绪 agent_id=%s 检索 %dms 引用 %d 条 历史 %d 条", agent_id, ctx.retrieval_ms, len(ctx.citations), len(lc_messages) - 1)
    return ctx


@dataclass(frozen=True)
class DebugTurn:
    """装配页调试的一轮（docs/15 3.4）：调试对象的配置、前端带来的调试历史、source=debug 的运行记录。不建会话、不落消息。"""

    agent_id: int
    user_id: int
    role: str
    message: str
    history: tuple
    run_id: int
    config: AgentRunConfig
    config_source: str  # inline 编辑器当前内容 / draft 已保存的草稿 / live 线上版本


def prepare_debug(db: Session, user, agent_id: int, message: str, history: list[dict], config_source: str, config: AgentIn | None) -> DebugTurn:
    """解析调试对象的配置并建运行记录。所有拒绝都在写库之前：消息全空白 400、智能体不存在 404、
    inline / draft 的引用校验与保存同一口径（模型不存在 404、停用 400、工具或知识库缺失 400）、live 却从未发布 400。
    线上版本的模型后来被停用这类情况与线上对话一样，在流里以"模型不可用"结束。"""
    if not message.strip():
        raise BizError(400, "消息不能为空")
    agent = db.get(Agent, agent_id)
    if agent is None:
        raise BizError(404, "智能体不存在")
    if config_source == "inline":
        if config is None:  # inline 就是"用请求里带的当前编辑器内容"，不带就没得调试
            raise BizError(400, "inline 调试必须带上当前配置")
        cfg = run_config_from_snapshot(agent_id, agent_service.inline_snapshot(db, config))
    elif config_source == "draft":
        draft = snapshot_of(agent)
        agent_service.validate_agent_config(db, draft["model_id"], draft["tool_ids"], draft["kb_ids"])
        cfg = run_config_from_snapshot(agent_id, draft)
    else:
        if agent.published_version is None:
            raise BizError(400, "智能体还没有发布过，没有线上版本可调试")
        cfg = load_version_config(db, agent_id, agent.published_version)
    # 调试运行照常记成本（模型消耗要能追溯），运营指标按 source=debug 排除（D-05）
    run = run_service.create_run(db, "chat", user.id, agent_id=agent_id, model_id=cfg.model_id,
                                 input_data={"message": message, "config_source": config_source}, source="debug", agent_version=cfg.version)
    return DebugTurn(agent_id, user.id, user.role, message, tuple(history), run.id, cfg, config_source)


def build_debug_context(db: Session, turn: DebugTurn) -> ChatContext:
    """调试上下文：配置取调试对象，历史用前端带来的调试历史，按与线上相同的记忆条数截断，不模拟会话摘要。
    工具闸门按 source=debug 判定（与线上对话分开留痕）。"""
    ctx = _context_from_config(db, turn.config, turn.message, turn.role, trace=True, run_id=turn.run_id, source="debug")
    recent = list(turn.history)[-ctx.history_count:] if ctx.history_count else []
    ctx.history_messages = [HumanMessage(content=h["content"]) if h["role"] == "user" else AIMessage(content=h["content"]) for h in recent]
    ctx.history_messages.append(HumanMessage(content=turn.message))
    return ctx


def save_assistant_message(db: Session, conversation_id: int, content: str, citations: list, usage: dict, tool_calls: list | None = None,
                           run_id: int | None = None, reasoning: str | None = None, status: str = "complete",
                           error: str | None = None) -> Message:
    """落一条 assistant 消息（含引用、token 用量、工具调用记录与思维链）并返回。run_id 是这一轮的运行记录，幂等回放据此找回首次的回答。
    status / error 是回答的结束状态（docs/15 CH-06）：complete 正常答完；cancelled、failed 由下面两个收尾函数写。"""
    msg = Message(conversation_id=conversation_id, role="assistant", content=content, citations=citations, token_usage=usage,
                  tool_calls=tool_calls or [], run_id=run_id, reasoning=(reasoning or None), status=status, error=error)
    db.add(msg)
    db.commit()
    db.refresh(msg)
    return msg


def finalize_run(db: Session, run_id: int, status: str, content: str | None = None, usage: dict | None = None, error: str | None = None) -> None:
    """对话结束收尾运行记录（委托 run_service.finalize_run，幂等：终态不会被二次覆盖）。"""
    run = db.get(Run, run_id)
    if run:
        output = {"content": content} if content is not None else None
        run_service.finalize_run(db, run, status, output=output, usage=usage, error=error)


def finalize_cancelled_chat(db: Session, run_id: int, conversation_id: int, partial_content: str,
                            citations: list, usage: dict, tool_calls: list, reasoning: str | None = None) -> bool:
    """客户端中断（停止按钮/断网）时的收尾：落一条 status=cancelled 的回答（正文是已生成的部分），运行记录置为 cancelled。

    一个字都没生成也落（正文为空，docs/15 CH-06）：刷新后界面上仍是"一问 + 已停止"，能就地重新生成，
    而不是只剩一条孤零零的用户消息。空正文的回答不进模型上下文（conversation_service.context_messages）。
    幂等：运行已是终态（正常 done 或 failed）则什么都不做，不会重复写消息。返回是否实际收尾。

    例外是"运行记录页点了取消"（run_service.cancel_run）：那边先把运行改成 cancelled，这里随后才停下来，
    回答还没落——补上回答与用量；回答已经在了就是重复收尾，照样什么都不做。
    """
    run = db.get(Run, run_id, populate_existing=True)  # 取消发生在别的会话里，不能用本会话缓存的状态判断
    if run is None:
        return False
    cancelled_elsewhere = run.status == "cancelled" and not db.query(Message.id).filter(Message.run_id == run_id, Message.role == "assistant").first()
    if run.status in run_service.FINAL_STATUSES and not cancelled_elsewhere:
        return False
    save_assistant_message(db, conversation_id, partial_content, citations, usage or {}, tool_calls, run_id=run_id,
                           reasoning=reasoning, status="cancelled")
    if cancelled_elsewhere:
        run_service.attach_cancelled_result(db, run, {"content": partial_content}, usage or None)
    else:
        run_service.finalize_run(db, run, "cancelled", output={"content": partial_content}, usage=usage or None)
    return True


def finalize_failed_chat(db: Session, run_id: int, conversation_id: int, partial_content: str, citations: list,
                         tool_calls: list, *, error: str, public_error: str, reasoning: str | None = None,
                         duration_known: bool = True) -> Message | None:
    """一轮对话出错时的收尾（docs/15 CH-06）：落一条 status=failed 的回答，运行记录置为 failed。返回这条回答；运行已是终态返回 None。

    error 是内部原因（只进 runs.error 供排查），public_error 是已脱敏、给使用者看的文案（进 messages.error，
    随历史返回、刷新后仍能看到"生成失败 + 原因"）。正文是失败前已生成的部分（可能为空），failed 的回答不进模型上下文。
    用量不记（与改造前失败轮次的口径一致：流式用量多在最后一块才给，失败时拿到的往往不完整）。
    先 rollback：失败可能来自上一步写库（会话处于失败状态），而这一轮之前写的东西都已各自提交，回滚只丢掉那半截写入。
    """
    db.rollback()
    run = db.get(Run, run_id)
    if run is None or run.status in run_service.FINAL_STATUSES:
        return None
    msg = save_assistant_message(db, conversation_id, partial_content, citations, {}, tool_calls, run_id=run_id,
                                 reasoning=reasoning, status="failed", error=public_error)
    run_service.finalize_run(db, run, "failed", output={"content": partial_content} if partial_content else None, error=error,
                             duration_known=duration_known)
    return msg
