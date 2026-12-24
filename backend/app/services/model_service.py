import asyncio
import copy
import logging
import time
from typing import Any

from langchain_core.messages import HumanMessage
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.config import settings
from app.core.audit import record_audit
from app.core.exceptions import BizError
from app.core.pagination import PageParams, SortParams, apply_sort, paginate
from app.core.security import encrypt_secret
from app.core.sql_like import contains_pattern
from app.db.session import rows_to_dict
from app.db.models import Agent, ModelConfig, SystemSetting, User
from app.model_gateway import breaker, llm_log
from app.model_gateway.gateway import build_llm, guarded_ainvoke
from app.schemas import ModelDefaultsIn, ModelIn
from app.services import agent_service

logger = logging.getLogger(__name__)

SORTABLE = {"id": ModelConfig.id, "name": ModelConfig.name, "provider": ModelConfig.provider, "updated_at": ModelConfig.updated_at}

# 系统默认模型存 system_settings（值形如 {"model_id": N}）：key → 界面 / 报错里的中文名
DEFAULT_CHAT_KEY = "default_chat_model_id"
SYSTEM_TASK_KEY = "system_task_model_id"
DEFAULT_MODEL_KEYS = {DEFAULT_CHAT_KEY: "默认对话模型", SYSTEM_TASK_KEY: "系统任务模型"}


class _Related:
    """一页模型的关联信息（引用智能体数、创建人、备用模型名）：各一次查询，内存装配，不逐行查库。"""

    def __init__(self, db: Session, models: list):
        self.counts = {mid: len(agent_ids) for mid, agent_ids in agent_service.agent_ids_using_models(db, {m.id for m in models}).items()}
        creator_ids = {m.created_by for m in models if m.created_by}
        self.creators = rows_to_dict(db.query(User.id, User.username).filter(User.id.in_(creator_ids)).all()) if creator_ids else {}
        fallback_ids = {m.fallback_model_id for m in models if m.fallback_model_id}
        self.fallbacks = rows_to_dict(db.query(ModelConfig.id, ModelConfig.name).filter(ModelConfig.id.in_(fallback_ids)).all()) if fallback_ids else {}

    def to_dict(self, m: ModelConfig) -> dict:
        """模型配置 → 对外字典（永不带密钥）。"""
        return {
            "id": m.id, "name": m.name, "provider": m.provider, "api_base": m.api_base, "model_name": m.model_name,
            "default_params": m.default_params or {}, "is_enabled": m.is_enabled,
            "capabilities": m.capabilities or [], "context_window": m.context_window,
            "fallback_model_id": m.fallback_model_id, "fallback_model_name": self.fallbacks.get(m.fallback_model_id),
            "price_input": m.price_input, "price_output": m.price_output,
            "agents_count": int(self.counts.get(m.id, 0)), "created_by": m.created_by, "created_by_username": self.creators.get(m.created_by),
            "created_at": m.created_at.isoformat() if m.created_at else None,
            "updated_at": m.updated_at.isoformat() if m.updated_at else None,
        }


def _check_fallback(db: Session, fallback_id: int | None, *, model_id: int | None = None, current: int | None = None) -> None:
    """备用模型的合法性：不能是自己，必须存在且启用（400）。没改动就不查：备用后来被停用时，改别的字段照样能保存。

    允许互为备用（A 的备用是 B、B 的备用是 A）：运行时只切一次、不顺着往下找，不会来回切。
    """
    if fallback_id is None or fallback_id == current:
        return
    if fallback_id == model_id:
        raise BizError(400, "备用模型不能是自己")
    fallback = db.get(ModelConfig, fallback_id)
    if fallback is None or not fallback.is_enabled:
        raise BizError(400, "备用模型不存在或已停用")


def list_models(db: Session, params: PageParams, q: str | None = None, provider: str | None = None, is_enabled: bool | None = None, sort: SortParams | None = None) -> dict:
    """分页列出模型配置：q 同时匹配名称与模型名（% _ \\ 按字面量），可按提供商、启用状态过滤，白名单排序；
    引用智能体数与创建人各一次查询装配。"""
    query = db.query(ModelConfig)
    if q:
        pattern = contains_pattern(q)
        query = query.filter(or_(
            ModelConfig.name.ilike(pattern, escape="\\"),
            ModelConfig.model_name.ilike(pattern, escape="\\"),
        ))
    if provider:
        query = query.filter(ModelConfig.provider == provider)
    if is_enabled is not None:
        query = query.filter(ModelConfig.is_enabled.is_(is_enabled))
    page = paginate(apply_sort(query, sort, SORTABLE, [ModelConfig.id.asc()]), params)
    related = _Related(db, page["items"])
    page["items"] = [related.to_dict(m) for m in page["items"]]
    return page


def create_model(db: Session, data: ModelIn, user: User) -> dict:
    """新建模型配置：API Key 加密后落库（库中不存明文），并写审计。"""
    if not data.api_key:
        raise BizError(400, "新建模型必须填写 API Key")
    _check_fallback(db, data.fallback_model_id)
    m = ModelConfig(
        name=data.name,
        provider=data.provider,
        api_base=data.api_base,
        api_key_enc=encrypt_secret(data.api_key),
        model_name=data.model_name,
        default_params=data.default_params.to_dict(),
        capabilities=data.capabilities,
        context_window=data.context_window,
        fallback_model_id=data.fallback_model_id,
        price_input=data.price_input,
        price_output=data.price_output,
        created_by=user.id,
    )
    db.add(m)
    db.commit()
    db.refresh(m)
    record_audit(db, user, "create", "model", m.id, detail={"name": m.name})
    return _Related(db, [m]).to_dict(m)


def get_model(db: Session, model_id: int) -> ModelConfig:
    """按 ID 取模型配置，不存在抛 BizError(404)。"""
    m = db.get(ModelConfig, model_id)
    if m is None:
        raise BizError(404, "模型不存在")
    return m


def get_model_detail(db: Session, model_id: int) -> dict:
    """模型详情：附引用它的智能体清单（草稿或线上版本引用，口径见 agent_service.agent_ids_using_models）。"""
    m = get_model(db, model_id)
    agent_ids = agent_service.agent_ids_using_models(db, {model_id})[model_id]
    agents = [{"id": a.id, "name": a.name, "status": a.status} for a in db.query(Agent).filter(Agent.id.in_(agent_ids)).order_by(Agent.id).all()] if agent_ids else []
    return {**_Related(db, [m]).to_dict(m), "agents": agents}


# ---------- 系统默认模型（docs/15 RS-02）----------

def _setting_model_id(value) -> int | None:
    """从 system_settings.value 里取 model_id：只认正整数（或纯数字字符串），其余一律当未配置。

    值是 JSONB，可能被手工改库或旧脚本写坏（"abc"、1.5、true、负数）：直接 int() 会让模型列表与
    对话热路径（system_task_model）整体 500，这里宁可当"没配置"退回智能体自己的模型。
    """
    mid = value.get("model_id") if isinstance(value, dict) else None
    if isinstance(mid, bool):
        return None
    if isinstance(mid, int):
        return mid if mid > 0 else None
    if isinstance(mid, str) and mid.strip().isdigit():
        return int(mid.strip()) or None
    return None


def _default_ids(db: Session) -> dict[str, int | None]:
    """一次查出两个默认用途指向的模型 ID；没配置 / 值不合法一律当未配置。"""
    keys = list(DEFAULT_MODEL_KEYS)
    rows = db.query(SystemSetting.key, SystemSetting.value).filter(SystemSetting.key.in_(keys)).all()
    out: dict[str, int | None] = {key: None for key in keys}
    for key, value in rows:
        out[key] = _setting_model_id(value)
    return out


def _default_ref(models: dict, model_id: int | None) -> dict | None:
    """默认用途 → {"id", "name"}；模型已删除 / 停用时返回 None（存的值不动，重新启用后自动恢复展示）。"""
    m = models.get(model_id) if model_id else None
    return {"id": m.id, "name": m.name} if m is not None and m.is_enabled else None


def get_model_defaults(db: Session) -> dict:
    """系统默认模型：默认对话模型（新建智能体预选）与系统任务模型（对话摘要 / 检索改写）。"""
    ids = _default_ids(db)
    wanted = {mid for mid in ids.values() if mid}
    models = {m.id: m for m in db.query(ModelConfig).filter(ModelConfig.id.in_(wanted)).all()} if wanted else {}
    return {
        "default_chat_model": _default_ref(models, ids[DEFAULT_CHAT_KEY]),
        "system_task_model": _default_ref(models, ids[SYSTEM_TASK_KEY]),
    }


def update_model_defaults(db: Session, data: ModelDefaultsIn, user: User) -> dict:
    """改系统默认模型：只接受启用中的模型（不存在 / 已停用 400）；null 表示清除；同值重复提交不写审计。"""
    incoming = {DEFAULT_CHAT_KEY: data.default_chat_model_id, SYSTEM_TASK_KEY: data.system_task_model_id}
    wanted = {mid for mid in incoming.values() if mid is not None}
    models = {m.id: m for m in db.query(ModelConfig).filter(ModelConfig.id.in_(wanted)).all()} if wanted else {}
    for mid in incoming.values():
        if mid is None:
            continue
        m = models.get(mid)
        if m is None or not m.is_enabled:
            raise BizError(400, "模型不存在或已停用")

    before = _default_ids(db)
    rows = {row.key: row for row in db.query(SystemSetting).filter(SystemSetting.key.in_(list(DEFAULT_MODEL_KEYS))).all()}
    changed: dict = {}
    for key, mid in incoming.items():
        if before.get(key) == mid:
            continue
        changed[key] = {"before": before.get(key), "after": mid}
        row = rows.get(key)
        if mid is None:
            if row is not None:
                db.delete(row)
        elif row is None:
            db.add(SystemSetting(key=key, value={"model_id": mid}, updated_by=user.username))
        else:
            row.value = {"model_id": mid}
            row.updated_by = user.username
    db.flush()
    result = get_model_defaults(db)
    if changed:
        # 顺序要求：flush → 序列化（result 已算好）→ 审计（自带 commit）
        record_audit(db, user, "update", "system_setting", None, detail={"defaults": changed})
    return result


def system_task_model(db: Session) -> ModelConfig | None:
    """系统任务模型（对话摘要、检索改写用）；未配置 / 已停用 / 熔断中返回 None，调用方退回智能体自己的模型。

    熔断中按"没配置"处理，不换另一个模型重试：一次请求打两家上游比降级更糟。
    """
    setting = db.get(SystemSetting, SYSTEM_TASK_KEY)
    mid = _setting_model_id(setting.value) if setting is not None else None
    if mid is None:
        return None
    m = db.get(ModelConfig, mid)
    if m is None or not m.is_enabled:
        return None
    if any(b["model_id"] == m.id for b in breaker.status()):
        return None
    return m


def _default_use_labels(db: Session, model_id: int) -> list[str]:
    """该模型当前承担哪些系统默认用途（中文名列表）。"""
    ids = _default_ids(db)
    return [label for key, label in DEFAULT_MODEL_KEYS.items() if ids.get(key) == model_id]


def _reject_if_default(db: Session, model_id: int) -> None:
    """删除 / 停用正被设为系统默认的模型 → 409，要求先更换默认模型。"""
    labels = _default_use_labels(db, model_id)
    if labels:
        raise BizError(409, f"该模型是系统默认模型（{' / '.join(labels)}），请先更换默认模型")


def update_model(db: Session, model_id: int, data: ModelIn, user: User) -> dict:
    """覆盖式更新模型配置；api_key 为空表示沿用已有密钥，仅当提交了新的非空 Key 时才重新加密覆盖。
    写审计 update（2026-09-29 起，docs/15 RS-06；此前改地址、换密钥都不留痕）：detail 只记改了哪些字段，密钥只记"已更换"。"""
    m = get_model(db, model_id)
    _check_fallback(db, data.fallback_model_id, model_id=m.id, current=m.fallback_model_id)
    fields = ("name", "provider", "api_base", "model_name", "default_params", "capabilities", "context_window",
              "fallback_model_id", "price_input", "price_output")
    before = {f: getattr(m, f) for f in fields}
    m.name = data.name
    m.provider = data.provider
    m.api_base = data.api_base
    if data.api_key:
        m.api_key_enc = encrypt_secret(data.api_key)
    m.model_name = data.model_name
    m.default_params = data.default_params.to_dict()
    m.capabilities = data.capabilities
    m.context_window = data.context_window
    m.fallback_model_id = data.fallback_model_id
    m.price_input = data.price_input
    m.price_output = data.price_output
    changed = [f for f in fields if before[f] != getattr(m, f)]
    db.commit()
    db.refresh(m)
    if changed or data.api_key:
        record_audit(db, user, "update", "model", m.id, detail={"name": m.name, "changed": changed, **({"api_key": "已更换"} if data.api_key else {})})
    return _Related(db, [m]).to_dict(m)


def set_model_enabled(db: Session, model_id: int, enabled: bool, user: User) -> dict:
    """启用 / 停用模型（幂等）。停用后引用它的智能体对话直接 400"模型不可用"，写审计便于追溯是谁停的。

    停用正被设为系统默认的模型会被拒绝（409）：否则摘要 / 改写 / 新建智能体的默认值会指向不可用的模型。
    """
    m = get_model(db, model_id)
    if m.is_enabled and not enabled:
        _reject_if_default(db, m.id)
    if m.is_enabled != enabled:
        m.is_enabled = enabled
        db.commit()
        record_audit(db, user, "enable" if enabled else "disable", "model", m.id, detail={"name": m.name})
    return {"id": m.id, "is_enabled": m.is_enabled}


def delete_model(db: Session, model_id: int, user: User) -> None:
    """删除模型：草稿或线上版本仍引用它时拒绝删除（避免悬空 model_id），删除前写审计。

    agents.model_id 是外键，直接删会被数据库拒绝，这里提前给出可读的错误。线上版本的快照是 JSON、不受外键保护：
    草稿换了模型、线上还在用旧模型时删掉旧模型，线上对话会变成"模型不可用"（docs/15 3.2，2026-09-25 起一并检查）。
    """
    m = get_model(db, model_id)
    _reject_if_default(db, m.id)
    ref_count = len(agent_service.agent_ids_using_models(db, {model_id})[model_id])
    if ref_count:
        raise BizError(409, f"该模型已被 {ref_count} 个智能体引用（草稿或线上版本），无法删除")
    record_audit(db, user, "delete", "model", model_id, detail={"name": m.name})
    db.delete(m)
    db.commit()


def apply_batch_action(db: Session, model_id: int, action: str, user: User) -> None:
    """批量操作的单条执行（enable / disable / delete）。"""
    if action == "delete":
        delete_model(db, model_id, user)
    else:
        set_model_enabled(db, model_id, action == "enable", user)


def _chunk_text(chunk: Any) -> str:
    """流式分块的文本（content 可能是字符串或多段内容列表）。"""
    content = getattr(chunk, "content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(part.get("text") or "" for part in content if isinstance(part, dict))
    return ""


def _streaming_disabled(llm: Any) -> Any:
    """同一模型配置下关闭流式的新实例，只给非流式回退用。

    不能就地改 streaming：build_llm 的实例按模型配置缓存、对话依赖它流式输出，
    改了会把正在对话的那份也关掉。复制出来的这份共享 httpx 连接池（流式开关是每次调用私有的）。
    """
    copier = getattr(llm, "model_copy", None)
    if copier is not None:
        return copier(update={"streaming": False})
    clone = copy.copy(llm)
    clone.streaming = False
    return clone


async def _stream_ping(model: ModelConfig, llm: Any) -> tuple[str, int | None]:
    """流式 ping：返回 (文本, 首 token 毫秒)。首个分块即视为连通成功（与对话流式同一口径），读完 / 超时都关闭连接。"""
    stream = llm.astream([HumanMessage(content="ping")])
    recorder = llm_log.LlmCallRecorder(purpose="probe", model_id=model.id, model_name=model.name) if settings.LLM_LOG_ENABLED else None
    token = llm_log.bind(recorder) if recorder is not None else None
    started = time.perf_counter()
    ttft_ms: int | None = None
    parts: list[str] = []
    first = True

    async def _consume() -> None:
        nonlocal ttft_ms, first
        async for chunk in stream:
            if first:
                breaker.record_success(model.id, model.name)
                first = False
            if ttft_ms is None:
                ttft_ms = int((time.perf_counter() - started) * 1000)
                if recorder is not None:
                    recorder.mark_first_token()
            parts.append(_chunk_text(chunk))

    try:
        await asyncio.wait_for(_consume(), timeout=settings.MODEL_HTTP_TIMEOUT)
    except TimeoutError as e:
        if first:
            breaker.record_failure(model.id, model.name, e)
        if recorder is not None:
            recorder.finish(status="error", error=f"TimeoutError: 流式读取超过 {settings.MODEL_HTTP_TIMEOUT} 秒")
        raise TimeoutError(f"流式读取超过 {settings.MODEL_HTTP_TIMEOUT} 秒") from None
    except Exception as e:
        if first:
            breaker.record_failure(model.id, model.name, e)
        if recorder is not None:
            recorder.finish(status="error", error=f"{type(e).__name__}: {e}")
        raise
    finally:
        close = getattr(stream, "aclose", None)
        if close is not None:
            try:
                await close()
            except Exception:
                logger.info("连通测试的流式连接关闭失败 model_id=%s", model.id)
        if recorder is not None:
            recorder.finish()
            llm_log.unbind(token)
    return "".join(parts), ttft_ms


async def test_model(db: Session, model_id: int) -> dict:
    """连通性测试：发一条 ping 看模型是否可用，返回耗时 latency_ms 与首 token 耗时 ttft_ms。
    失败不抛异常，返回 ok=False 供前端展示。

    以探测模式绕过熔断的打开期判定：成功即关闭该模型的熔断，是人工恢复的手段。
    先用流式测首字（ttft_ms）；**任何**异常都退回与改动前完全相同的非流式测试（ttft_ms 为 null，
    latency_ms 取回退那次的耗时），成败与错误文案以回退结果为准 —— 不支持 SSE 的 OpenAI 兼容端点
    （回 200 + JSON、回 4xx、模型类没实现 astream）都靠这条兜住，不再靠异常类型白名单猜。
    """
    m = get_model(db, model_id)
    started = time.perf_counter()

    def elapsed(since: float | None = None) -> int:
        return int((time.perf_counter() - (since or started)) * 1000)

    fallback_started: float | None = None
    try:
        llm = build_llm(m)
        if hasattr(llm, "astream"):
            try:
                reply, ttft_ms = await _stream_ping(m, llm)
                return {"ok": True, "reply": (reply or "")[:100], "latency_ms": elapsed(), "ttft_ms": ttft_ms}
            except Exception as e:
                # 回退到非流式是已自愈的降级（老版本 vLLM、不支持 SSE 的代理网关），按 docs/06 第 13.3 节记 WARNING
                logger.warning("流式测首字未成功，连通测试退回非流式 model_id=%s：%s: %s", model_id, type(e).__name__, e)
        fallback_started = time.perf_counter()
        resp = await guarded_ainvoke(m, _streaming_disabled(llm), [HumanMessage(content="ping")], probe=True)
        return {"ok": True, "reply": (resp.content or "")[:100], "latency_ms": elapsed(fallback_started), "ttft_ms": None}
    except Exception as e:
        # 连通性测试的失败本身就是结果，返回给前端展示；同时留日志便于排查是网络还是鉴权
        logger.warning("模型连通性测试失败 model_id=%s name=%s error=%s", model_id, m.name, e)
        return {"ok": False, "error": str(e)[:300], "latency_ms": elapsed(fallback_started), "ttft_ms": None}

