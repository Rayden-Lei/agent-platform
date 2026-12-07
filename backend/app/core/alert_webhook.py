"""群机器人 webhook 推送（docs/15 OP-11，D-42 选 B）：把站内告警同时推到飞书 / 钉钉 / 企业微信 / 通用群。

为什么放在 core
---------------
告警事件源分布在 model_gateway（熔断）、rag（文档解析）、services（定时任务、API Key 配额）各层，
按 docs/06 第 1 节的依赖方向，model_gateway / rag 不能调 services，所以"写告警 + 推送"只能放 core。
本模块与 core/alerts.py 的关系：alerts 在一条新告警（fresh）提交成功后调 `dispatch`，
其余查询 / 配置管理在 services/alert_webhook_service.py。

调用方线程上不做任何 IO
-----------------------
熔断打开发生在对话请求线程上，推送要是同步发 HTTP，一次群机器人超时 5 秒就把用户请求拖住 5 秒。
所以 `dispatch` 只把任务丢进模块级有界线程池（懒创建、带锁，写法照 rag/pipeline.py 的 _executor），
真正的查询与发送都在 worker 线程里；提交任务失败也只记日志，绝不向调用方抛。

安全
----
- URL 与签名密钥解密后只在发送瞬间使用，用完即弃；
- 发送走 `outbound.request_with_checked_redirects`，每一跳重定向都重新做内网校验；
- 日志与 `last_error` 只保留"错误类型 / HTTP 状态 / 平台业务码"，URL 与密钥在写入前替换掉 ——
  httpx 的异常文本里常带完整 URL（含 access_token），原样落库等于把凭据写进表。

已知的坑
--------
- 钉钉签名的 HMAC key 是 secret、消息是 "timestamp\\nsecret"；飞书反过来：key 是 "timestamp\\nsecret"、消息为空。
  两边不能共用一个签名函数。
- 平台出错时常常仍返回 HTTP 200，必须看 body 里的 code / errcode。
- 限流状态是**进程内**的：多实例部署时每个实例各算各的 15 条/分钟，不是全平台共享。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlsplit, urlunsplit

import httpx
from sqlalchemy import func, update

from app.config import settings
from app.core import outbound
from app.core.security import decrypt_secret
from app.db.models import AlertWebhook
from app.db.session import SessionLocal

logger = logging.getLogger(__name__)

# 级别高低：只推送 rank >= webhook.min_severity 的告警（error > warning > info）
SEVERITY_RANK = {"error": 3, "warning": 2, "info": 1}
SEVERITY_LABEL = {"error": "错误", "warning": "警告", "info": "提示"}
KIND_LABEL = {"feishu": "飞书", "dingtalk": "钉钉", "wecom": "企业微信", "generic": "通用 Webhook"}

# 单条 webhook 每分钟最多 15 条：钉钉机器人上限是 20 条/分钟，超了会被封 10 分钟，
# 留 5 条余量给手工测试与重试。
RATE_LIMIT_PER_MINUTE = 15
RATE_WINDOW_SECONDS = 60
# 单次请求超时：群机器人接口正常在 1 秒内返回；5 秒足以覆盖跨地域网络抖动，又不至于拖住 worker
REQUEST_TIMEOUT = 5
# 网络错误 / 超时 / 5xx / 429 最多重试 3 次，退避 1、2、4 秒；其他 4xx 与业务错误码不重试
MAX_RETRIES = 3
RETRY_BACKOFF_SECONDS = (1, 2, 4)
# 凭据类查询参数：钉钉 access_token / sign / timestamp、企业微信 key，以及常见的 token / secret 命名
_CREDENTIAL_PARAM = re.compile(r"(?i)([?&](?:access_token|token|key|secret|sign|timestamp)=)[^&#\s'\"]+")

# 测试可替换：`_post`（真正的 HTTP）与 `_sleep`（退避等待），这样用例既不联网也不真的等 7 秒
_sleep = time.sleep

# 有界线程池：同一时刻最多 2 个 webhook 在发，避免告警风暴把线程数打爆。
# 懒创建 + 双检锁：模块导入时不拉起线程（测试、脚本导入本模块不该产生后台线程）。
_pool_lock = threading.Lock()
_pool: ThreadPoolExecutor | None = None

# 进程内限流：webhook_id → 最近 60 秒内的发送时刻（monotonic）。只在本进程内有效，见文件头。
_rate_lock = threading.Lock()
_rate_hits: dict[int, list[float]] = {}


@dataclass
class _Request:
    """一次发送所需的全部内容：地址、已序列化的 JSON 字节与请求头（签名对字节签名，不能二次序列化）。"""

    url: str
    body: bytes
    headers: dict[str, str]


@dataclass
class _Posted:
    """HTTP 结果的最小结构：状态码 + 原始正文。测试替换 `_post` 时返回它即可。"""

    status_code: int
    text: str


def _executor() -> ThreadPoolExecutor:
    """告警推送专用线程池（进程内单例，最多 2 个 worker）。"""
    global _pool
    if _pool is None:
        with _pool_lock:
            if _pool is None:
                _pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="alert-webhook")
    return _pool


# ---------- 对外入口 ----------

def dispatch(snapshot: dict[str, Any]) -> None:
    """把一条 fresh 告警交给后台线程发送；只提交任务，调用方线程上不做任何 IO。

    snapshot 只含 id / rule / severity / title / detail / link / occurrences：
    不带 ORM 对象、不带 Session —— worker 线程里另开会话，避免跨线程共用 Session。
    """
    try:
        _executor().submit(_deliver_all, dict(snapshot))
    except Exception:
        # 队列满 / 解释器正在退出：告警推送是旁路，不能因此影响原事件流程
        logger.warning("告警推送任务提交失败，已跳过 alert_id=%s", snapshot.get("id"), exc_info=True)


def _deliver_all(snapshot: dict[str, Any]) -> None:
    """worker：一次查询取出启用的 webhook，按级别过滤后逐个发送。"""
    try:
        db = SessionLocal()
        try:
            rows = [
                {
                    "id": w.id, "name": w.name, "kind": w.kind,
                    "url_enc": w.url_enc, "secret_enc": w.secret_enc,
                    "min_severity": w.min_severity,
                }
                for w in db.query(AlertWebhook).filter(AlertWebhook.is_enabled == True).all()  # noqa: E712
            ]
        finally:
            db.close()
    except Exception:
        logger.exception("查询 webhook 配置失败，本次告警未推送 alert_id=%s", snapshot.get("id"))
        return
    severity_rank = SEVERITY_RANK.get(str(snapshot.get("severity")), 0)
    for row in rows:
        if SEVERITY_RANK.get(row["min_severity"], 99) > severity_rank:
            continue
        try:
            _send_one(row, snapshot)
        except Exception:
            # 单个 webhook 的任何意外都不能让其余的收不到；错误详情已在 _send_one 里落库
            logger.warning("webhook 发送出现未预期异常 id=%s alert=%s", row["id"], snapshot.get("id"), exc_info=True)


# ---------- 单条发送 ----------

def _send_one(webhook: dict[str, Any], snapshot: dict[str, Any]) -> None:
    """发一条告警到单个 webhook，并回写 last_sent_at / last_status / last_error。"""
    webhook_id, name = webhook["id"], webhook["name"]
    if not _take_slot(webhook_id):
        _record(webhook_id, "skipped", "超过每分钟 15 条，已跳过", sent=False)
        logger.warning("webhook 超过每分钟推送上限，已跳过 id=%s name=%s alert=%s", webhook_id, name, snapshot.get("id"))
        return

    url = secret = None
    try:
        url = decrypt_secret(webhook["url_enc"])
        secret = decrypt_secret(webhook["secret_enc"]) if webhook["secret_enc"] else None
        request = _build_request(webhook["kind"], url, secret, _alert_content(snapshot), snapshot)
    except Exception as e:
        message = _clean_error(f"{type(e).__name__}：{e}", url, secret)
        _record(webhook_id, "failed", message)
        logger.warning("webhook 准备发送失败 id=%s name=%s alert=%s error=%s", webhook_id, name, snapshot.get("id"), type(e).__name__)
        return

    outcome = _post_with_retry(webhook["kind"], request)
    if outcome.ok:
        _record(webhook_id, "ok", None)
        return

    _record(webhook_id, "failed", _clean_error(outcome.message, url, secret))
    logger.warning("webhook 发送失败 id=%s name=%s alert=%s error=%s", webhook_id, name, snapshot.get("id"), outcome.kind)


@dataclass
class _Outcome:
    ok: bool
    message: str
    kind: str


def _post_with_retry(kind: str, request: _Request) -> _Outcome:
    """单次请求 + 可重试错误退避重试（最多 MAX_RETRIES 次）。"""
    message = "发送失败"
    error_kind = "unknown"
    for attempt in range(MAX_RETRIES + 1):
        try:
            posted = _post(request)
            ok, retryable, message, error_kind = _judge(kind, posted)
        except httpx.TimeoutException:
            ok, retryable, message, error_kind = False, True, "请求超时", "timeout"
        except outbound.OutboundBlocked as e:
            # 出站策略拒绝时重试没有意义（目标还是同一个内网地址）
            ok, retryable, message, error_kind = False, False, f"地址被出站策略拒绝：{e}", "blocked"
        except httpx.HTTPError as e:
            ok, retryable, message, error_kind = False, True, f"网络错误：{type(e).__name__}：{e}", "network"
        except Exception as e:
            ok, retryable, message, error_kind = False, False, f"{type(e).__name__}：{e}", "exception"
        if ok:
            return _Outcome(True, "", "")
        if not retryable or attempt >= MAX_RETRIES:
            break
        _sleep(RETRY_BACKOFF_SECONDS[attempt])
    return _Outcome(False, message, error_kind)


def _judge(kind: str, posted: _Posted) -> tuple[bool, bool, str, str]:
    """判断一次响应是否成功，以及失败是否值得重试。

    平台出错时常常仍返回 HTTP 200：飞书看 code / StatusCode，钉钉与企业微信看 errcode，
    只有通用 webhook 退回 HTTP 状态码。
    """
    status = posted.status_code
    if 200 <= status < 300:
        if kind == "generic":
            return True, False, "", ""
        try:
            data = json.loads(posted.text or "{}")
        except (ValueError, TypeError):
            return False, False, "返回内容不是 JSON", "invalid_body"
        if not isinstance(data, dict):
            return False, False, "返回内容不是 JSON 对象", "invalid_body"
        if kind == "feishu":
            code = data.get("code", data.get("StatusCode"))
            if code in (0, "0"):
                return True, False, "", ""
            detail = data.get("msg") or data.get("StatusMessage") or ""
            return False, False, f"平台返回错误（code={code}）：{detail}".rstrip("："), "biz_error"
        errcode = data.get("errcode")
        if errcode in (0, "0"):
            return True, False, "", ""
        return False, False, f"平台返回错误（errcode={errcode}）：{data.get('errmsg') or ''}".rstrip("："), "biz_error"
    if status == 429 or status >= 500:
        return False, True, f"HTTP {status}", f"http_{status}"
    return False, False, f"HTTP {status}", f"http_{status}"


def _post(request: _Request) -> _Posted:
    """真正发一次 POST：走 outbound 的逐跳校验，超时 5 秒。测试替换它即可不联网。"""
    resp = outbound.request_with_checked_redirects(
        request.url, method="POST", timeout=REQUEST_TIMEOUT,
        content=request.body, headers=request.headers,
    )
    return _Posted(resp.status_code, resp.text)


def _take_slot(webhook_id: int, now: float | None = None) -> bool:
    """进程内滑动窗口限流：60 秒内第 16 条返回 False。"""
    current = time.monotonic() if now is None else now
    with _rate_lock:
        hits = [t for t in _rate_hits.get(webhook_id, []) if current - t < RATE_WINDOW_SECONDS]
        if len(hits) >= RATE_LIMIT_PER_MINUTE:
            _rate_hits[webhook_id] = hits
            return False
        hits.append(current)
        _rate_hits[webhook_id] = hits
        return True


def reset_rate_limit() -> None:
    """清空进程内限流状态（测试用；生产不需要调用）。"""
    with _rate_lock:
        _rate_hits.clear()


def _record(webhook_id: int, status: str, error: str | None, sent: bool = True) -> None:
    """短会话、单条 UPDATE 回写最近发送结果；失败只记日志（不能再反向影响调用方）。"""
    db = SessionLocal()
    try:
        values: dict[str, Any] = {"last_status": status, "last_error": error or None, "updated_at": func.now()}
        if sent:
            values["last_sent_at"] = func.now()
        db.execute(update(AlertWebhook).where(AlertWebhook.id == webhook_id).values(**values))
        db.commit()
    except Exception:
        db.rollback()
        logger.warning("回写 webhook 发送结果失败 id=%s status=%s", webhook_id, status, exc_info=True)
    finally:
        db.close()


def _clean_error(message: str, url: str | None, secret: str | None) -> str:
    """写库 / 日志前去掉 URL 与密钥（httpx 的异常文本常带完整 URL）。

    只按原样替换不够：钉钉加签后实际请求的地址是"原地址 + &timestamp=…&sign=…"，替换掉原地址前缀后
    签名还留在文本里；异常里的地址也可能被规范化（编码、大小写）而与原文对不上。所以再按参数名把
    凭据类查询参数的值一律打码，兜住这两种情况。
    """
    text = str(message or "")
    if url:
        text = text.replace(url, "<webhook 地址>")
    if secret:
        text = text.replace(secret, "***")
    text = _CREDENTIAL_PARAM.sub(r"\1***", text)
    return text[:500]


# ---------- 报文与签名 ----------

def _json_bytes(payload: dict[str, Any]) -> bytes:
    """与签名、发送共用同一份字节：签名必须对实际发出的内容计算，不能各序列化一次。"""
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _hmac_sha256_b64(key: bytes, message: bytes) -> str:
    return base64.b64encode(hmac.new(key, message, hashlib.sha256).digest()).decode("ascii")


def _feishu_signature(secret: str, timestamp: str) -> str:
    """飞书：key = "{timestamp}\\n{secret}"，消息为空字节串，结果是 base64。"""
    return _hmac_sha256_b64(f"{timestamp}\n{secret}".encode("utf-8"), b"")


def _dingtalk_signature(secret: str, timestamp_ms: str) -> str:
    """钉钉：key = secret，消息 = "{timestamp}\\n{secret}"；结果 base64（URL 编码由 _append_query 统一做）。

    与飞书 **方向相反**，不能共用一个函数（见文件头"已知的坑"）。
    """
    return _hmac_sha256_b64(secret.encode("utf-8"), f"{timestamp_ms}\n{secret}".encode("utf-8"))


def _append_query(url: str, params: dict[str, str]) -> str:
    """给 URL 追加查询参数；保留原有 query（钉钉机器人地址自带 access_token）。"""
    parts = urlsplit(url)
    extra = "&".join(f"{quote(k, safe='')}={quote(v, safe='')}" for k, v in params.items())
    query = f"{parts.query}&{extra}" if parts.query else extra
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, parts.fragment))


def _build_request(kind: str, url: str, secret: str | None, content: str,
                   snapshot: dict[str, Any] | None, timestamp: int | None = None) -> _Request:
    """按平台拼报文与签名。timestamp 可显式传入（测试用固定值），不传取当前时间。"""
    headers = {"Content-Type": "application/json"}
    if kind == "feishu":
        body: dict[str, Any] = {"msg_type": "text", "content": {"text": content}}
        if secret:
            ts = str(timestamp if timestamp is not None else int(time.time()))
            body["timestamp"] = ts
            body["sign"] = _feishu_signature(secret, ts)
        return _Request(url, _json_bytes(body), headers)

    if kind == "dingtalk":
        target = url
        if secret:
            ts = str(timestamp if timestamp is not None else int(time.time() * 1000))
            target = _append_query(url, {"timestamp": ts, "sign": _dingtalk_signature(secret, ts)})
        body = {"msgtype": "text", "text": {"content": content}}
        return _Request(target, _json_bytes(body), headers)

    if kind == "wecom":
        # 企业微信群机器人没有签名：secret 在服务层就被忽略，这里也无视传入值
        body = {"msgtype": "text", "text": {"content": content}}
        return _Request(url, _json_bytes(body), headers)

    if kind == "generic":
        alert = {
            "id": (snapshot or {}).get("id"),
            "rule": (snapshot or {}).get("rule"),
            "severity": (snapshot or {}).get("severity"),
            "title": (snapshot or {}).get("title"),
            "detail": (snapshot or {}).get("detail"),
            "link": (snapshot or {}).get("link"),
            "occurrences": (snapshot or {}).get("occurrences"),
        }
        raw = _json_bytes({"event": "alert", "alert": alert})
        if secret:
            ts = str(timestamp if timestamp is not None else int(time.time()))
            signature = hmac.new(secret.encode("utf-8"), f"{ts}.".encode("utf-8") + raw, hashlib.sha256).hexdigest()
            headers["X-Timestamp"] = ts
            headers["X-Signature"] = "sha256=" + signature
        return _Request(url, raw, headers)

    raise ValueError(f"未知的 webhook 类型：{kind}")


# ---------- 消息内容 ----------

def _alert_content(snapshot: dict[str, Any]) -> str:
    """告警文本：级别 + 标题 / 正文（截 300 字）/ 累计次数 / 站内链接（配了 PUBLIC_BASE_URL 才有）。"""
    severity = str(snapshot.get("severity") or "info")
    lines = [f"【{SEVERITY_LABEL.get(severity, severity)}】{snapshot.get('title') or '告警'}"]
    detail = str(snapshot.get("detail") or "").strip()
    if detail:
        lines.append(detail[:300])
    lines.append(f"累计 {snapshot.get('occurrences') or 1} 次")
    link = snapshot.get("link")
    base = (settings.PUBLIC_BASE_URL or "").rstrip("/")
    if base and link:
        lines.append(base + (link if link.startswith("/") else "/" + link))
    return "\n".join(lines)


def _test_content(kind: str) -> str:
    """测试消息：固定文案，让群里一眼看出是手工点的测试、而不是真实故障。"""
    return f"【提示】这是一条测试消息，来自 {KIND_LABEL.get(kind, 'Webhook')}"


# ---------- 测试发送（管理端 POST /alert-webhooks/{id}/test）----------

def send_test(webhook_id: int) -> dict[str, Any]:
    """同步发一条测试消息：单次尝试、超时 5 秒、不重试；回写 last_* 并返回结果。

    与告警推送共用报文与签名实现，但**不走限流**：这是管理员当场点的按钮，结果要立刻可见。
    """
    db = SessionLocal()
    try:
        w = db.get(AlertWebhook, webhook_id)
        if w is None:
            return {"ok": False, "status_code": None, "error": "webhook 不存在"}
        kind, name = w.kind, w.name
        url_enc, secret_enc = w.url_enc, w.secret_enc
    finally:
        db.close()

    url = secret = None
    posted: _Posted | None = None
    error: str | None = None
    error_kind = "unknown"
    ok = False
    try:
        url = decrypt_secret(url_enc)
        secret = decrypt_secret(secret_enc) if secret_enc else None
        request = _build_request(kind, url, secret, _test_content(kind), None)
        posted = _post(request)
        ok, _, error, error_kind = _judge(kind, posted)
    except outbound.OutboundBlocked as e:
        error, error_kind = f"地址被出站策略拒绝：{e}", "blocked"
    except httpx.TimeoutException:
        error, error_kind = "请求超时", "timeout"
    except httpx.HTTPError as e:
        error, error_kind = f"网络错误：{type(e).__name__}：{e}", "network"
    except Exception as e:
        error, error_kind = f"{type(e).__name__}：{e}", "exception"

    cleaned = _clean_error(error, url, secret) if error else None
    _record(webhook_id, "ok" if ok else "failed", None if ok else cleaned)
    if not ok:
        # 日志只带错误类型（与告警推送同口径），原因文本已回写 last_error
        logger.warning("webhook 测试发送失败 id=%s name=%s error=%s", webhook_id, name, error_kind)
    return {"ok": ok, "status_code": posted.status_code if posted else None, "error": None if ok else cleaned}
