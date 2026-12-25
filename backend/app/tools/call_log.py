"""工具调用留痕（docs/15 RS-09）：每次执行写一行 tool_calls，供工具页看近况、运行详情看用了什么。

只由 executor.execute_tool 使用 —— 它是全部来源（对话、工作流、定时任务、工具页测试）的唯一执行入口，
留痕放在这一层就不会有哪条路漏记。写失败只记日志：留痕坏了不能让工具跟着用不了。
"""
import json
import logging
import time
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from app.db.models import ToolCall
from app.db.session import SessionLocal
from app.model_gateway.llm_log import clamp_text, mask_body
from app.tools.permission import ToolCallContext

logger = logging.getLogger(__name__)

# 参数、结果、错误各留多少字：够看清"传了什么、回了什么"，不把整页网页正文再存一份
SUMMARY_MAX_CHARS = 2000


class CallRecorder:
    """一次调用的留痕：开始执行前创建，结束后用 finish / abort 得到要写的一行，交给 save。

    构造时就把工具行与参数取成普通值：save 会放到别的线程去写库，那时再读 ORM 对象，
    可能碰上它已过期、要用调用方的会话重新加载 —— 会话不能跨线程用。
    """

    def __init__(self, call: ToolCallContext, arguments: dict, scrub: Callable[[str], str]):
        self._scrub = scrub
        self._row = {"tool_id": call.tool.id, "tool_name": call.tool.name, "source": call.source,
                     "run_id": call.run_id, "agent_id": call.agent_id,
                     "arguments": self._summary(arguments), "started_at": datetime.now(timezone.utc)}
        self._clock = time.perf_counter()

    def _text(self, text: str) -> str | None:
        return clamp_text(self._scrub(text), SUMMARY_MAX_CHARS)[0]

    def _summary(self, value: Any) -> str | None:
        """先按键名打码再序列化，最后把凭据明文换掉（有的接口会把请求头原样回显）。"""
        return self._text(json.dumps(mask_body(value), ensure_ascii=False, default=str))

    def finish(self, result: dict) -> dict:
        """正常返回时的一行：工具自己报的错（{"error": ...}）算失败，被闸门拦下的单列为拒绝。"""
        error = result.get("error")
        status = "denied" if result.get("denied") else "failed" if error else "success"
        return self._done(status, result=self._summary(result), error=self._text(str(error)) if error else None)

    def abort(self, reason: str) -> dict:
        """执行中途被取消或抛出异常时的一行，没有结果可记。"""
        return self._done("failed", result=None, error=self._text(reason))

    def _done(self, status: str, *, result: str | None, error: str | None) -> dict:
        return {**self._row, "status": status, "result": result, "error": error,
                "duration_ms": round((time.perf_counter() - self._clock) * 1000)}


def save(row: dict) -> None:
    """写一行调用记录。自己开短会话：调用方多半正处在一次对话或工作流的事务里，留痕不该参与它的提交与回滚。"""
    db = SessionLocal()
    try:
        db.add(ToolCall(**row))
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("工具调用留痕失败 tool=%s source=%s run=%s", row["tool_name"], row["source"], row["run_id"])
    finally:
        db.close()
