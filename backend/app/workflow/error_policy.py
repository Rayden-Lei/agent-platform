"""工作流节点的失败处理（docs/15 WF-10）：配置解析、可重试判定、带重试的执行包装器。

为什么单独一个模块：引擎（engine.py）已经九百多行，且"什么算可重试的故障"要按第三方库的
异常类型判断（httpx / openai），把这些放进引擎会让它继续膨胀、也没法单独测。

分工：
- `parse_error_handling`：节点 config.error_handling → ErrorPolicy。不合法抛 BizError(400)，
  保存 / 发布时由 validation.validate_graph 汇总成结构错误，运行时由 build_workflow 兜底。
- `is_retryable`：只认**传输层故障**（超时、连接失败、上游 5xx）。业务错误（BizError 4xx）、
  配置错误、代码节点的执行错误、审核驳回、取消一律不重试 —— 重试它们只会把同一个错误再犯一遍。
- `wrap_with_error_handling`：包在节点函数外面做重试与失败后处理。它不认识引擎的
  _start_node / _finish_node，日志相关的能力由引擎以回调（mark_exception）注入，避免反向依赖。
"""
import contextvars
import logging
import time
from dataclasses import dataclass
from typing import Any, Callable

from langgraph.errors import GraphInterrupt

from app.core.exceptions import BizError
from app.workflow import cancel

logger = logging.getLogger(__name__)

# 只有这五类动作节点可以配失败处理；条件 / 循环 / 审核 / 并行 / 汇聚节点的控制流语义由引擎固定，
# 给它们套重试或默认输出会绕过分支配对，所以配置里出现也一律忽略（编辑器同样不显示）。
ACTION_NODE_TYPES = frozenset({"agent", "tool", "kb_retrieval", "code", "http"})

MAX_RETRIES_LIMIT = 5
RETRY_INTERVAL_MAX_MS = 5000
TIMEOUT_MIN_S = 1
TIMEOUT_MAX_S = 600
DEFAULT_TIMEOUT_S = 30.0
DEFAULT_RETRY_INTERVAL_MS = 1000
ON_ERROR_VALUES = ("fail", "default", "branch")

# 重试等待按小片睡：一次睡满的话，等待期间被取消也要等睡完才能停（"立即停止"要求逐片查取消标记）
_WAIT_SLICE_S = 0.05

# 当前尝试序号与本次尝试的节点日志 id：由包装器写入、_start_node 读取（见 engine）。
# 用 contextvars 而不是参数，是因为节点函数签名 (state) -> dict 被十来个工厂共用，改签名要动全仓。
# 日志 id 的三种取值：-1 = 节点还没开始（拿不到日志，只能直接失败）；0 = 试运行没有运行记录；
# 正数 = 该次尝试的 run_nodes.id（失败被接住时改成 exception）。
_attempt_var: contextvars.ContextVar[int] = contextvars.ContextVar("wf_node_attempt", default=1)
_rn_id_var: contextvars.ContextVar[int] = contextvars.ContextVar("wf_node_rn_id", default=-1)


def current_attempt() -> int:
    """当前是第几次尝试（从 1 开始）。没有配失败处理的节点恒为 1。"""
    return _attempt_var.get()


def note_attempt_rn_id(rn_id: int) -> None:
    """引擎 _start_node 写入：记下本次尝试的日志行 id（试运行为 0），失败收尾时据此决定怎么收场。"""
    _rn_id_var.set(rn_id)


@dataclass(frozen=True)
class ErrorPolicy:
    """一个动作节点的失败处理配置。字段取值已校验过，引擎直接使用。"""

    max_retries: int = 0
    retry_interval_ms: int = DEFAULT_RETRY_INTERVAL_MS
    timeout_s: float = DEFAULT_TIMEOUT_S
    on_error: str = "fail"
    default_output: Any = None


def _bounded_int(value: Any, label: str, lo: int, hi: int, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise BizError(400, f"{where}的{label}必须是整数")
    if value < lo or value > hi:
        raise BizError(400, f"{where}的{label}须在 {lo}～{hi} 之间（当前 {value}）")
    return value


def _bounded_number(value: Any, label: str, lo: float, hi: float, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BizError(400, f"{where}的{label}必须是数字")
    if value < lo or value > hi:
        raise BizError(400, f"{where}的{label}须在 {lo:g}～{hi:g} 之间（当前 {value:g}）")
    return float(value)


def parse_error_handling(node_type: str | None, config: dict | None, node_id: str | None = None) -> ErrorPolicy | None:
    """解析节点 config.error_handling。不适用（非动作节点）或没配置时返回 None，行为与存量图完全一致。

    不合法抛 BizError(400)，文案带节点与字段：validate_graph 把它收成结构错误（保存即拦），
    build_workflow 直接 400（手写 graph 的调用方）。
    """
    if node_type not in ACTION_NODE_TYPES:
        return None
    raw = (config or {}).get("error_handling")
    if raw is None:
        return None
    where = f"节点 {node_id} 的失败处理配置" if node_id else "失败处理配置"
    if not isinstance(raw, dict):
        raise BizError(400, f"{where}必须是对象")
    max_retries = _bounded_int(raw.get("max_retries", 0), "重试次数（max_retries）", 0, MAX_RETRIES_LIMIT, where)
    interval = _bounded_int(raw.get("retry_interval_ms", DEFAULT_RETRY_INTERVAL_MS),
                           "重试间隔（retry_interval_ms）", 0, RETRY_INTERVAL_MAX_MS, where)
    timeout = DEFAULT_TIMEOUT_S
    # 超时只对 HTTP 节点生效（其他节点的耗时由模型 / 工具 / 沙箱自己的超时管），别的节点上填了也不报错
    if node_type == "http" and raw.get("timeout_s") is not None:
        timeout = _bounded_number(raw.get("timeout_s"), "超时秒数（timeout_s）", TIMEOUT_MIN_S, TIMEOUT_MAX_S, where)
    on_error = raw.get("on_error", "fail")
    if on_error not in ON_ERROR_VALUES:
        raise BizError(400, f"{where}的 on_error 只能是 {' / '.join(ON_ERROR_VALUES)}（当前 {on_error!r}）")
    if on_error == "default" and "default_output" not in raw:
        raise BizError(400, f"{where}选择使用默认输出（on_error=default）时必须填写 default_output")
    return ErrorPolicy(max_retries=max_retries, retry_interval_ms=interval, timeout_s=timeout,
                       on_error=on_error, default_output=raw.get("default_output"))


# 可重试的第三方异常类型：按实际安装的包收集，导入失败就跳过那一类，不让引擎因为缺包起不来
_RETRYABLE_TYPES: list[type[BaseException]] = [TimeoutError, ConnectionError]
_STATUS_ERROR_TYPES: list[type[BaseException]] = []
try:  # httpx 是引擎的硬依赖，这里仍按可缺省写，保持与 openai 同一形状
    import httpx

    _RETRYABLE_TYPES.extend([httpx.TimeoutException, httpx.ConnectError])
    _STATUS_ERROR_TYPES.append(httpx.HTTPStatusError)
except ImportError:  # pragma: no cover - 依赖缺失时由引擎自身报错
    logger.warning("httpx 不可用，HTTP 类异常不参与重试判定")

try:
    import openai

    _RETRYABLE_TYPES.extend([openai.APITimeoutError, openai.APIConnectionError])
    _STATUS_ERROR_TYPES.append(openai.APIStatusError)
except ImportError:  # pragma: no cover - 依赖缺失时由模型网关自身报错
    logger.warning("openai SDK 不可用，模型类异常不参与重试判定")


def is_retryable(exc: BaseException) -> bool:
    """这次异常值不值得再试一次：只有超时、连接失败、上游 5xx 算。

    取消与审核中断永远不重试（它们不是故障，重试等于无视调用方的意图）；
    业务错误（BizError 4xx）、配置错误、代码节点执行错误也不重试 —— 同样的输入再来一次结果不会变。
    """
    if isinstance(exc, (cancel.RunCancelled, GraphInterrupt)):
        return False
    for kind in _STATUS_ERROR_TYPES:
        if isinstance(exc, kind):
            # httpx 的 response.status_code / openai 的 status_code 都取一次，4xx 是业务错误，不重试
            code = getattr(getattr(exc, "response", None), "status_code", None) or getattr(exc, "status_code", None)
            return bool(code and int(code) >= 500)
    return isinstance(exc, tuple(_RETRYABLE_TYPES))


def _wait_before_retry(run_id: int | None, interval_ms: int) -> None:
    """两次尝试之间等待，期间逐片检查取消标记：被取消立刻抛 RunCancelled，不再发起下一次尝试。"""
    remaining = max(0, int(interval_ms)) / 1000.0
    while remaining > 0:
        cancel.raise_if_cancelled(run_id)
        step = min(remaining, _WAIT_SLICE_S)
        time.sleep(step)
        remaining -= step
    cancel.raise_if_cancelled(run_id)


def wrap_with_error_handling(
    fn: Callable[[dict], dict],
    *,
    policy: ErrorPolicy,
    node_type: str,
    node_id: str,
    run_id: int | None,
    mark_exception: Callable[[int, Any, str], None],
) -> Callable[[dict], dict]:
    """把一次尝试包成"按策略重试 / 失败后接住"的节点函数。

    - 每次尝试各留一条节点日志（attempt 由引擎的 _start_node 按当前序号写）；
    - 只有 is_retryable 的异常才重试，业务错误一次就放弃；
    - 重试耗尽后：on_error=fail 原样抛出（整条运行失败，现状）；default / branch 把本次日志
      改成 exception（运行继续），并按策略给出节点输出；试运行没有运行记录，不写日志但同样接住；
    - RunCancelled 与 GraphInterrupt 原样抛出，绝不吞成"失败后继续"。
    - 节点在 _start_node 之前就抛（拿不到日志 id）时直接失败，不写半截日志。
    """
    def run(state: dict) -> dict:
        attempt = 0
        while True:
            attempt += 1
            token = _attempt_var.set(attempt)
            _rn_id_var.set(-1)
            try:
                out = fn(state)
            except (cancel.RunCancelled, GraphInterrupt):
                raise
            except Exception as exc:  # noqa: BLE001 逐类型判定在 is_retryable 里，这里要接住全部以便重试
                rn_id = _rn_id_var.get()
                if is_retryable(exc) and attempt <= policy.max_retries:
                    logger.warning("工作流节点 %s（%s）第 %s 次尝试失败，%sms 后重试：%s",
                                   node_id, node_type, attempt, policy.retry_interval_ms, exc)
                    _wait_before_retry(run_id, policy.retry_interval_ms)
                    continue
                if policy.on_error == "fail" or rn_id < 0:
                    # 还没开始就抛（配置错误之类）拿不到日志行：直接失败，不假装"已处理"
                    raise
                handled = policy.default_output if policy.on_error == "default" else {"error": str(exc)}
                if rn_id:
                    mark_exception(rn_id, handled, str(exc))
                logger.warning("工作流节点 %s（%s）失败，按 on_error=%s 继续运行：%s",
                               node_id, node_type, policy.on_error, exc)
                delta: dict = {"output": handled, "node_outputs": {node_id: handled}}
                if policy.on_error == "branch":
                    delta["node_routes"] = {node_id: "error"}
                return delta
            else:
                if policy.on_error == "branch":
                    # 成功走普通出边：路由值写进 state，由条件边读取（没画普通出边时映射到 END）
                    return {**(out or {}), "node_routes": {node_id: "ok"}}
                return out
            finally:
                _attempt_var.reset(token)

    return run
