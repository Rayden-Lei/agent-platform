"""模型网关：把数据库中的 ModelConfig 统一转成 LangChain ChatModel（OpenAI 兼容协议），并给调用套上熔断。

集中处理 API Key 解密、base_url 归一化、流式开关与调用参数合并（模型默认 ← 智能体覆盖），
上层（对话、工作流 agent 节点、连通测试）只面对 ChatOpenAI 实例与三个 guarded_* 包装。
"""
import asyncio
import logging
import threading
from collections import OrderedDict
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from langchain_openai import ChatOpenAI

from app.config import settings
from app.core.http import async_client, sync_client
from app.core.security import decrypt_secret
from app.db.models import ModelConfig
from app.model_gateway import breaker, llm_log
from app.model_gateway.reasoning import ReasoningChatOpenAI

logger = logging.getLogger(__name__)

# 按 (模型 id, updated_at, 生效参数) 缓存 ChatOpenAI 实例：底层 httpx 连接池得以复用，省掉每次对话的 TLS 握手；
# 模型配置任何改动都会刷新 updated_at，自然换新实例。实例本身线程安全，流式状态是每次调用私有的。
_LLM_CACHE: "OrderedDict[tuple, ChatOpenAI]" = OrderedDict()
_LLM_CACHE_LOCK = threading.Lock()
_LLM_CACHE_MAX = 64

# 模型调用参数的白名单，与 schemas.ModelParams 一致；库里的存量值也只认这几个键
PARAM_KEYS = ("temperature", "top_p", "max_tokens", "thinking")


def effective_params(model: ModelConfig, overrides: dict | None = None) -> dict:
    """生效参数：模型 default_params ← 智能体 params 覆盖。只认白名单键；值为空的键不覆盖，即"留空 = 继承模型默认"。"""
    merged = {k: v for k, v in (model.default_params or {}).items() if k in PARAM_KEYS and v is not None}
    merged.update({k: v for k, v in (overrides or {}).items() if k in PARAM_KEYS and v is not None})
    return merged


def build_llm(model: ModelConfig, overrides: dict | None = None):
    """根据模型配置构建 LangChain ChatModel（OpenAI 兼容协议），同一配置 + 同一生效参数复用实例。

    overrides 传智能体的 params（对话、工作流智能体节点都传；摘要、连通测试用模型默认）；
    2026-09-25 前这里只读模型默认，智能体的"高级参数"从未生效。
    返回的实例默认开启 streaming（对话接口依赖流式输出）；temperature / top_p / max_tokens 只在设置了时透传，
    thinking（disabled / enabled）以 extra_body 透传给 DeepSeek 类混合推理模型。
    max_retries 显式传 MODEL_MAX_RETRIES（默认 0）：不设的话 SDK 默认重试 2 次，超时类故障一次"失败"
    实际要等 3 × MODEL_HTTP_TIMEOUT；故障处理统一交给熔断器。
    """
    params = effective_params(model, overrides)
    key = (model.id, str(model.updated_at), model.api_base, model.model_name, tuple(sorted(params.items())))
    with _LLM_CACHE_LOCK:
        cached = _LLM_CACHE.get(key)
        if cached is not None:
            _LLM_CACHE.move_to_end(key)
            return cached
    llm = _new_llm(model, params)
    with _LLM_CACHE_LOCK:
        # 只淘汰这个模型的旧配置实例（updated_at 不同）；同一配置下参数不同的实例共存，
        # 否则共用一个模型的两个智能体交替对话会互相把对方挤出缓存、每次重建连接池
        for old_key in [k for k in _LLM_CACHE if k[0] == model.id and k[1] != key[1]]:
            _LLM_CACHE.pop(old_key, None)
        _LLM_CACHE[key] = llm
        while len(_LLM_CACHE) > _LLM_CACHE_MAX:
            _LLM_CACHE.popitem(last=False)
    return llm


def reset_llm_cache() -> None:
    """测试用：清空实例缓存。"""
    with _LLM_CACHE_LOCK:
        _LLM_CACHE.clear()


def _new_llm(model: ModelConfig, params: dict):
    # 显式标成 dict[str, Any]：这是异构的参数字典（字符串、数字、bool、httpx 客户端混在一起）。
    # 不标的话检查器会推成 dict[str, str | int | Client | AsyncClient]，解包给 ChatOpenAI 时
    # 每个参数都判成那个联合类型（同一行报 50 个 reportArgumentType）。标 Any 是如实描述，
    # 不是掩盖——真正的约束由 ChatOpenAI 的构造签名在运行时报错。
    kwargs: dict[str, Any] = dict(
        model=model.model_name,
        api_key=decrypt_secret(model.api_key_enc),  # 库里存的是加密后的 Key，构建时解密
        base_url=model.api_base.rstrip("/"),  # 兼容配置里末尾带斜杠的 base_url
        timeout=settings.MODEL_HTTP_TIMEOUT,
        max_retries=settings.MODEL_MAX_RETRIES,
        streaming=True,
        stream_usage=True,
        # 回环地址（本机 oMLX 等）不走代理环境变量；远程厂商保持默认行为
        http_client=sync_client(model.api_base, settings.MODEL_HTTP_TIMEOUT),
        # 异步 client 挂上采集传输层：每次请求的地址、请求体、响应原文都会落进 llm_calls
        # （见 llm_log）。采集器按"当前这次调用"绑定，没绑定时这层直接透传，开销是一次 isinstance。
        http_async_client=llm_log.wrap_client(async_client(model.api_base, settings.MODEL_HTTP_TIMEOUT),
                                              llm_log.LlmCallRecorder()),
    )
    if params.get("temperature") is not None:
        kwargs["temperature"] = params["temperature"]
    if params.get("max_tokens"):
        kwargs["max_tokens"] = params["max_tokens"]
    if params.get("top_p") is not None:
        kwargs["top_p"] = params["top_p"]
    # 思考模式（DeepSeek 等混合推理模型）：关闭后首字节从 8 秒级降到 3 秒级；未设置时不发该字段，避免不认识的上游报 400
    if params.get("thinking") in ("disabled", "enabled"):
        kwargs["extra_body"] = {"thinking": {"type": params["thinking"]}}
    # 用子类而不是 ChatOpenAI：1.6.0 起它不再提取 reasoning_content（见 reasoning.py 顶部说明）
    return ReasoningChatOpenAI(**kwargs)


@dataclass(frozen=True)
class ModelCall:
    """一个可以发起调用的模型：配置行（熔断、日志、计费按它归属）与按它构建的 LLM 实例。"""

    model: ModelConfig
    llm: Any


async def astream_with_fallback(primary: ModelCall, fallback: ModelCall | None, open_stream: Callable[[Any], AsyncIterator], *,
                                on_switch: Callable[[BaseException], Awaitable[None]], purpose: str = "chat", run_id: int | None = None):
    """带备用模型的流式调用（docs/15 RS-03，D-37 选 A）：主模型在第一个分块出来之前失败、且换模型可能有用时，切到备用模型重来一次。

    只在首个分块之前切：已经吐出内容再换，会拼出两段不同模型的回答。只切一次：备用也失败就把备用的错误抛出去，
    不顺着备用的备用往下找。open_stream(llm) 用给定的 LLM 打开流；on_switch 在切换那一刻、备用开始之前调用一次。
    """
    started = False
    try:
        async for item in guarded_astream(primary.model, open_stream(primary.llm), purpose=purpose, run_id=run_id):
            started = True
            yield item
        return
    except Exception as e:
        if started or fallback is None or not breaker.can_fail_over(e):
            raise
        log_switch(primary.model, fallback.model, e, run_id)
        await on_switch(e)
    async for item in guarded_astream(fallback.model, open_stream(fallback.llm), purpose=purpose, run_id=run_id):
        yield item


def log_switch(primary: ModelConfig, fallback: ModelConfig, reason: BaseException, run_id: int | None) -> None:
    """切换是"异常但已自愈"，记 WARN（docs/06 第 13.3 节）；对话与工作流节点两处共用一种写法，便于检索。"""
    logger.warning("主模型不可用，切换到备用模型 run_id=%s 主模型=%s（%s） 备用=%s（%s） 原因=%s: %s",
                   run_id, primary.id, primary.name, fallback.id, fallback.name, type(reason).__name__, str(reason)[:200])


def guarded_invoke(model: ModelConfig, llm, input_value, *, purpose: str = "chat", run_id: int | None = None):
    """同步调用 + 熔断：打开期直接抛 BizError(503) 不请求上游；结果按熔断器规则记录。

    同步路径（工作流 agent 节点、检索改写、摘要）也要记日志：这些调用的报文同样只能靠原始
    记录排查，只记对话那一路会让人误以为"只有对话会花 token"。binding 用 token 精确还原。
    """
    breaker.before_call(model.id, model.name)
    recorder = llm_log.LlmCallRecorder(purpose=purpose, run_id=run_id, model_id=model.id, model_name=model.name) \
        if settings.LLM_LOG_ENABLED else None
    token = llm_log.bind(recorder) if recorder is not None else None
    try:
        resp = llm.invoke(input_value)
    except Exception as e:
        breaker.record_failure(model.id, model.name, e)
        if recorder is not None:
            recorder.finish(status="error", error=f"{type(e).__name__}: {e}")
        raise
    finally:
        if recorder is not None:
            recorder.finish()
            if token is not None:
                llm_log.unbind(token)
    breaker.record_success(model.id, model.name)
    return resp


def usage_of(message: Any) -> dict:
    """从一次模型返回里取 token 用量，统一成 {prompt_tokens, completion_tokens, total_tokens}。

    取不到就返回空字典（例如打桩的模型、某些厂商不回 usage）：宁可不记，也不编一个 0 出来
    —— 0 会被当成"确实没花 token"，而缺失能被看出来是没采集到。
    """
    um = getattr(message, "usage_metadata", None) or getattr(message, "response_metadata", {}).get("token_usage")
    if not um:
        return {}
    prompt = int(um.get("input_tokens") or um.get("prompt_tokens") or 0)
    completion = int(um.get("output_tokens") or um.get("completion_tokens") or 0)
    total = int(um.get("total_tokens") or 0) or prompt + completion
    if not (prompt or completion or total):
        return {}
    return {"prompt_tokens": prompt, "completion_tokens": completion, "total_tokens": total}


async def guarded_ainvoke(model: ModelConfig, llm, input_value, *, probe: bool = False,
                         purpose: str = "probe", run_id: int | None = None):
    """异步调用 + 熔断。probe=True 跳过打开期判定（连通测试用作人工恢复手段），结果照常记录。

    同样绑采集器：非流式调用（摘要、检索改写、连通测试）的请求与响应也要留全貌。
    被取消（追问建议等到一半来了新消息，docs/15 CH-16）不是上游的错，不计入熔断。
    调用日志：还没收到响应就取消的在这里注明；已经开始吐字的由传输层按收到的部分记，与点"停止"同一口径。
    """
    if not probe:
        breaker.before_call(model.id, model.name)
    recorder = llm_log.LlmCallRecorder(purpose=purpose, run_id=run_id, model_id=model.id, model_name=model.name) \
        if settings.LLM_LOG_ENABLED else None
    token = llm_log.bind(recorder) if recorder is not None else None
    try:
        resp = await llm.ainvoke(input_value)
    except asyncio.CancelledError:
        if recorder is not None:
            recorder.finish(status="error", error="调用方已取消，没有等到结果")
        raise
    except Exception as e:
        breaker.record_failure(model.id, model.name, e)
        if recorder is not None:
            recorder.finish(status="error", error=f"{type(e).__name__}: {e}")
        raise
    finally:
        if recorder is not None:
            recorder.finish()
            if token is not None:
                llm_log.unbind(token)
    breaker.record_success(model.id, model.name)
    return resp


async def guarded_astream(model: ModelConfig, stream, *, purpose: str = "chat", run_id: int | None = None):
    """包装异步流 + 熔断：拿到首个 chunk 视为成功；建立流之前的异常计失败；流中途断开不计数。

    同时绑定模型调用采集器（llm_log）：这一轮里发生的每次上游请求都会被记录
    （地址、请求体、响应原文、工具定义、用量）。采集器在流收尾时落库；
    中途被客户端取消时也照常落一次（status=cancelled 由异常路径写入）。
    """
    breaker.before_call(model.id, model.name)
    recorder = llm_log.LlmCallRecorder(purpose=purpose, run_id=run_id, model_id=model.id, model_name=model.name) \
        if settings.LLM_LOG_ENABLED else None
    token = llm_log.bind(recorder) if recorder is not None else None
    first = True
    try:
        async for item in stream:
            if first:
                breaker.record_success(model.id, model.name)
                first = False
            yield item
    except Exception as e:
        if first:
            breaker.record_failure(model.id, model.name, e)
        if recorder is not None:
            recorder.finish(status="error", error=f"{type(e).__name__}: {e}")
        raise
    finally:
        # 无论正常结束、异常还是被取消，都要落一次记录（没读到响应体时记一次空，便于看到"请求发了但没回"）
        if recorder is not None:
            recorder.finish()
            if token is not None:
                llm_log.unbind(token)
