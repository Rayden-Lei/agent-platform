"""PDF 解析：调用 MinerU 在线解析 API（替代本地 pypdf 文本层提取）。

为什么换成 MinerU
------------------
pypdf 只读 PDF 的文本层：扫描件提取为空；字体 ToUnicode 映射不全时中文会变成康熙部首
（"门诊" 提取成 "⻔诊"），检索直接搜不到；表格也会被压成散行、多栏阅读顺序错乱。
MinerU 走版面分析 + OCR，按页返回结构化文本，表格还原成 "列1 | 列2" 的行，扫描件也能识别。

接口流程（v4）
--------------
1. POST /api/v4/file-urls/batch             申请上传链接（返回 batch_id 与预签名 PUT URL）
2. PUT 预签名 URL                           上传原始 PDF（不要带 Content-Type，OSS 签名会不匹配）
3. GET  /api/v4/extract-results/batch/{id}  轮询，直到 state=done（返回 full_zip_url）
4. 下载 ZIP，读 *_content_list.json（每块带 page_idx），按页聚合成解析片段

工程化行为
----------
- 缓存：按 PDF 内容 sha256 + 解析参数（模型/语言/是否 OCR）落盘，命中直接返回，不重复消耗额度；
  默认目录是系统临时目录下的 agent-platform/mineru-cache，可用 MINERU_CACHE_DIR 指向持久卷；
  过期按 MINERU_CACHE_MAX_AGE_DAYS、数量按 MINERU_CACHE_MAX_ENTRIES 清理。
- 重试：申请链接/轮询/上传/下载遇到网络错误、HTTP 429、5xx 自动重试（指数退避）；
  配置错误（没 key）、4xx 业务错误、任务 failed 不重试，避免无意义地重复消耗额度。
- 安全：所有外部地址逐跳过 outbound 校验（禁内网），不跟随重定向；ZIP 不落盘解压。

配置见 config.py 的 MINERU_*；MINERU_API_KEY 为空时 PDF 解析直接失败（按需求不做本地兜底）。
"""
from __future__ import annotations

import glob
import hashlib
import json
import logging
import os
import re
import tempfile
import time
import zipfile
from urllib.parse import urlsplit

import httpx

from app.config import settings
from app.core import outbound

logger = logging.getLogger(__name__)

# 单个请求的超时：创建任务/查结果很快；上传与下载按大文件留足
_API_TIMEOUT_SECONDS = 30
_UPLOAD_TIMEOUT_SECONDS = 300
_DOWNLOAD_TIMEOUT_SECONDS = 300
# 缓存结构版本：segments 结构或解析参数变化时递增，旧缓存自动失效
_CACHE_VERSION = "1"


class MinerUError(RuntimeError):
    """MinerU 调用失败。message 直接作为文档解析失败原因展示。"""


class MinerUConfigError(MinerUError):
    """配置问题（如未配置 key）：重试没有意义。"""


class MinerURetryableError(MinerUError):
    """网络抖动 / 服务端 429 / 5xx：可以重试。"""


def parse_pdf_via_mineru(file_path: str) -> list[dict]:
    """调用 MinerU 解析 PDF，按页返回 [{content, meta:{type:"pdf", page}}]。

    page 从 1 起（MinerU 的 page_idx 是 0 起）；空白页跳过，整份无文字时返回占位片段，
    与改造前 pypdf 的返回契约保持一致（上层据"空列表"判断解析失败，两者含义不同）。
    """
    if not settings.MINERU_API_KEY:
        raise MinerUConfigError("未配置 MINERU_API_KEY，无法解析 PDF")

    file_name = os.path.basename(file_path) or "document.pdf"
    started = time.monotonic()

    cache_key = _cache_key(file_path) if settings.MINERU_CACHE_ENABLED else ""
    if cache_key:
        cached = _cache_read(cache_key)
        if cached is not None:
            logger.info("MinerU 缓存命中 file=%s pages=%d key=%s", file_name, len(cached), cache_key[:12])
            return cached

    segments = _parse_pdf_online(file_path)
    logger.info("MinerU 解析完成 file=%s pages=%d 用时=%.1fs", file_name, len(segments), time.monotonic() - started)
    if cache_key:
        _cache_write(cache_key, segments)
    return segments


def _parse_pdf_online(file_path: str) -> list[dict]:
    """真正的在线解析流程（不含缓存）。"""
    file_name = os.path.basename(file_path) or "document.pdf"
    batch_id, upload_url = _create_batch(file_name)
    _upload_file(upload_url, file_path)
    zip_url = _wait_for_result(batch_id)
    blocks = _download_content_list(zip_url)
    return content_list_to_segments(blocks)


def _with_retry(fn, *, what: str):
    """执行 fn，遇到 MinerURetryableError 按指数退避重试；其他异常直接抛。"""
    attempts = max(0, settings.MINERU_MAX_RETRIES) + 1
    last: MinerUError | None = None
    for attempt in range(1, attempts + 1):
        try:
            return fn()
        except MinerURetryableError as e:
            last = e
            if attempt >= attempts:
                break
            delay = max(0.0, settings.MINERU_RETRY_BACKOFF_SECONDS) * (2 ** (attempt - 1))
            logger.warning("MinerU %s失败（第 %d/%d 次，%.1f 秒后重试）：%s", what, attempt, attempts, delay, e)
            time.sleep(delay)
    assert last is not None
    raise last


def _base_url() -> str:
    return (settings.MINERU_BASE_URL or "https://mineru.net").rstrip("/")


def _headers() -> dict:
    return {"Authorization": f"Bearer {settings.MINERU_API_KEY}", "Content-Type": "application/json"}


def _client(timeout: float) -> httpx.Client:
    """MinerU 专用客户端：默认直连（见 config.MINERU_TRUST_ENV 的注释）。

    不跟随重定向：上传/下载地址是外部输入，跟到别的主机就绕过了出站校验。
    """
    return httpx.Client(timeout=timeout, follow_redirects=False, trust_env=settings.MINERU_TRUST_ENV)


def _request(method: str, url: str, *, timeout: float, **kwargs) -> httpx.Response:
    """发一次 MinerU 请求：先过出站校验（公网可达、禁内网），网络错误与 429/5xx 自动重试。

    上传/下载地址是 MinerU 返回的外部输入，同样要先校验，避免响应被篡改后把请求引到内网。
    """
    def _do() -> httpx.Response:
        _assert_public(url)
        try:
            with _client(timeout) as client:
                resp = client.request(method, url, **kwargs)
        except httpx.HTTPError as e:
            raise MinerURetryableError(f"MinerU 请求失败：{e}") from e
        # 429/5xx 要在重试循环内部抛，_with_retry 才能接住；放到循环外等于不重试
        if resp.status_code == 429 or resp.status_code >= 500:
            raise MinerURetryableError(f"MinerU 服务暂时不可用（HTTP {resp.status_code}）：{(resp.text or '')[:200]}")
        return resp

    return _with_retry(_do, what=f"{method} {urlsplit(url).path}")


def _assert_public(url: str) -> None:
    try:
        outbound.check_url(url)
    except outbound.OutboundBlocked as e:
        raise MinerUError(f"MinerU 地址不可访问：{e}") from e


def _json_data(resp: httpx.Response, what: str) -> dict:
    """校验 MinerU 统一返回体 {code, msg, data}：HTTP 非 200 或 code != 0 都算失败。"""
    if resp.status_code != 200:
        raise MinerUError(f"MinerU {what}失败（HTTP {resp.status_code}）：{(resp.text or '')[:200]}")
    try:
        body = resp.json()
    except ValueError as e:
        raise MinerUError(f"MinerU {what}返回的不是 JSON：{(resp.text or '')[:200]}") from e
    if body.get("code") != 0:
        raise MinerUError(f"MinerU {what}失败（{body.get('code')}）：{body.get('msg') or ''}")
    return body.get("data") or {}


def _create_batch(file_name: str) -> tuple[str, str]:
    """申请上传链接，返回 (batch_id, 预签名上传地址)。"""
    payload = {
        "enable_formula": True,
        "enable_table": True,
        "language": settings.MINERU_LANGUAGE or "ch",
        "model_version": settings.MINERU_MODEL_VERSION or "vlm",
        "files": [{"name": file_name, "is_ocr": True}],
    }
    resp = _request("POST", f"{_base_url()}/api/v4/file-urls/batch",
                    timeout=_API_TIMEOUT_SECONDS, headers=_headers(), json=payload)
    data = _json_data(resp, "申请上传链接")
    batch_id = data.get("batch_id")
    urls = data.get("file_urls") or []
    if not batch_id or not urls:
        raise MinerUError("MinerU 申请上传链接返回缺少 batch_id/file_urls")
    return str(batch_id), str(urls[0])


def _upload_file(upload_url: str, file_path: str) -> None:
    """PUT 原始 PDF 到预签名地址。

    不带 Content-Type：OSS 预签名把 header 一起签了，多带一个会 SignatureDoesNotMatch（实测）。
    读全量再上传：KB 单文件上限 200MB，与现有 MinIO 上传口径一致。
    预签名地址有效期内可重复 PUT（幂等覆盖），网络错误重试安全。
    """
    with open(file_path, "rb") as fh:
        content = fh.read()

    def _do() -> None:
        _assert_public(upload_url)
        try:
            with _client(_UPLOAD_TIMEOUT_SECONDS) as client:
                resp = client.put(upload_url, content=content)
        except httpx.HTTPError as e:
            raise MinerURetryableError(f"上传 PDF 到 MinerU 失败：{e}") from e
        if resp.status_code == 429 or resp.status_code >= 500:
            raise MinerURetryableError(f"上传 PDF 到 MinerU 失败（HTTP {resp.status_code}）")
        if resp.status_code not in (200, 201, 204):
            raise MinerUError(f"上传 PDF 到 MinerU 失败（HTTP {resp.status_code}）：{(resp.text or '')[:200]}")

    _with_retry(_do, what="上传 PDF")


def _wait_for_result(batch_id: str) -> str:
    """轮询批量任务直到完成，返回结果包 ZIP 地址；超时/失败抛 MinerUError。"""
    url = f"{_base_url()}/api/v4/extract-results/batch/{batch_id}"
    deadline = time.monotonic() + max(1, settings.MINERU_TIMEOUT_SECONDS)
    interval = max(1, settings.MINERU_POLL_INTERVAL_SECONDS)
    state = ""
    while True:
        data = _json_data(_request("GET", url, timeout=_API_TIMEOUT_SECONDS, headers=_headers()), "查询解析结果")
        results = data.get("extract_result") or []
        item = results[0] if results else {}
        state = str(item.get("state") or "")
        if state == "done":
            zip_url = item.get("full_zip_url")
            if not zip_url:
                raise MinerUError("MinerU 解析完成但没有返回结果包地址")
            return str(zip_url)
        if state == "failed":
            # 任务失败是确定性的（文件损坏、格式不支持等），不自动重试，避免重复消耗额度
            raise MinerUError(f"MinerU 解析失败：{item.get('err_msg') or '未知原因'}")
        if time.monotonic() >= deadline:
            raise MinerUError(f"MinerU 解析超时（{settings.MINERU_TIMEOUT_SECONDS} 秒），最后状态：{state or 'unknown'}")
        time.sleep(interval)


def _download_content_list(zip_url: str) -> list:
    """下载结果 ZIP，只读取其中的 content_list.json（不落盘解压，防 ZIP 路径穿越）。"""
    _assert_public(zip_url)
    with tempfile.TemporaryDirectory() as tmp:
        zip_path = os.path.join(tmp, "result.zip")

        def _do() -> None:
            try:
                with _client(_DOWNLOAD_TIMEOUT_SECONDS) as client:
                    with client.stream("GET", zip_url) as resp:
                        if resp.status_code == 429 or resp.status_code >= 500:
                            raise MinerURetryableError(f"下载 MinerU 结果包失败（HTTP {resp.status_code}）")
                        if resp.status_code != 200:
                            raise MinerUError(f"下载 MinerU 结果包失败（HTTP {resp.status_code}）")
                        with open(zip_path, "wb") as fh:
                            for chunk in resp.iter_bytes():
                                fh.write(chunk)
            except httpx.HTTPError as e:
                raise MinerURetryableError(f"下载 MinerU 结果包失败：{e}") from e

        _with_retry(_do, what="下载结果包")

        try:
            with zipfile.ZipFile(zip_path) as zf:
                names = [n for n in zf.namelist()
                         if n == "content_list.json" or n.endswith("_content_list.json")]
                if not names:
                    raise MinerUError("MinerU 结果包中没有 content_list.json")
                # 同名多份时取路径最短的一份（子目录里的副本通常是重复产物）
                name = min(names, key=len)
                return json.loads(zf.read(name).decode("utf-8"))
        except zipfile.BadZipFile as e:
            raise MinerUError("MinerU 结果包不是有效的 ZIP") from e


# --------------------------------------------------------------------------- 缓存

def _cache_dir() -> str:
    return settings.MINERU_CACHE_DIR or os.path.join(tempfile.gettempdir(), "agent-platform-mineru-cache")


def _cache_path(key: str) -> str:
    return os.path.join(_cache_dir(), key[:2], key + ".json")


def _cache_key(file_path: str) -> str:
    """内容 sha256 + 解析参数：内容变了、模型/语言变了都重新解析。"""
    digest = hashlib.sha256()
    with open(file_path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    variant = "|".join([
        _CACHE_VERSION,
        settings.MINERU_MODEL_VERSION or "vlm",
        settings.MINERU_LANGUAGE or "ch",
        "formula=1", "table=1", "ocr=1",
    ])
    return hashlib.sha256((digest.hexdigest() + "|" + variant).encode("utf-8")).hexdigest()


def _cache_read(key: str) -> list[dict] | None:
    path = _cache_path(key)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        logger.warning("MinerU 缓存读取失败，按未命中处理：%s（%s）", path, e)
        return None
    segments = data.get("segments") if isinstance(data, dict) else None
    if not isinstance(segments, list) or not segments:
        logger.warning("MinerU 缓存内容无效，按未命中处理：%s", path)
        return None
    return segments


def _cache_write(key: str, segments: list[dict]) -> None:
    """写缓存失败只记 WARN：缓存是加速手段，不能影响解析结果本身。"""
    path = _cache_path(key)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp_path = path + f".{os.getpid()}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as fh:
            json.dump({"version": _CACHE_VERSION, "created_at": time.time(), "segments": segments},
                      fh, ensure_ascii=False)
        os.replace(tmp_path, path)
    except OSError as e:
        logger.warning("MinerU 缓存写入失败（不影响本次解析）：%s（%s）", path, e)
        return
    _cleanup_cache()


def _cleanup_cache() -> None:
    """按时间和数量清理缓存；清理失败不影响主流程。"""
    try:
        files = glob.glob(os.path.join(_cache_dir(), "*", "*.json"))
    except OSError:
        return
    max_age_days = max(0, settings.MINERU_CACHE_MAX_AGE_DAYS)
    now = time.time()
    alive: list[tuple[float, str]] = []
    for path in files:
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            continue
        if max_age_days and mtime < now - max_age_days * 86400:
            _remove_cache_file(path)
        else:
            alive.append((mtime, path))
    max_entries = max(0, settings.MINERU_CACHE_MAX_ENTRIES)
    if max_entries and len(alive) > max_entries:
        alive.sort()
        for _, path in alive[:len(alive) - max_entries]:
            _remove_cache_file(path)


def _remove_cache_file(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


# --------------------------------------------------------------------------- 结果解析

def content_list_to_segments(blocks: list) -> list[dict]:
    """把 MinerU content_list 按页聚合成 [{content, meta}]，空白页跳过。

    content_list 每块带 page_idx（0 起）与 type：text/title/table/image/equation/header/footer。
    同一页的多块按原顺序用换行拼接；表格转成 "列1 | 列2" 的纯文本（检索与嵌入对纯文本更友好）。
    """
    pages: dict[int, list[str]] = {}
    for block in blocks or []:
        if not isinstance(block, dict):
            continue
        try:
            page_idx = int(block.get("page_idx"))
        except (TypeError, ValueError):
            page_idx = 0
        text = _block_text(block)
        if text:
            pages.setdefault(page_idx, []).append(text)

    segments = []
    for page_idx in sorted(pages):
        content = "\n".join(pages[page_idx]).strip()
        if content:
            segments.append({"content": content, "meta": {"type": "pdf", "page": page_idx + 1}})
    # 与 pypdf 版本一致：整份没有文字也返回占位片段，避免上层把"解析成功但没内容"当成"解析失败"
    return segments or [{"content": "", "meta": {"type": "pdf"}}]


def _block_text(block: dict) -> str:
    """单个内容块的文字：表格/图片带标题与脚注，其余取 text/latex。"""
    block_type = str(block.get("type") or "")
    if block_type == "table":
        parts = [
            *_as_text_list(block.get("table_caption")),
            _html_table_to_text(block.get("table_body") or ""),
            *_as_text_list(block.get("table_footnote")),
        ]
        return "\n".join(p for p in parts if p.strip()).strip()
    if block_type == "image":
        parts = [*_as_text_list(block.get("img_caption")), *_as_text_list(block.get("img_footnote"))]
        return "\n".join(p for p in parts if p.strip()).strip()
    for key in ("text", "latex", "content"):
        value = block.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _as_text_list(value) -> list[str]:
    if not value:
        return []
    if isinstance(value, str):
        return [value]
    return [str(v) for v in value if str(v).strip()]


def _html_table_to_text(html: str) -> str:
    """HTML 表格转成每行一段的 "a | b | c" 文本；没有表格结构时剥标签兜底。"""
    if not html:
        return ""
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", html, flags=re.S | re.I)
    lines = []
    for row in rows:
        cells = re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row, flags=re.S | re.I)
        cells = [re.sub(r"<[^>]+>", "", cell).strip() for cell in cells]
        cells = [cell for cell in cells if cell]
        if cells:
            lines.append(" | ".join(cells))
    if not lines:
        plain = re.sub(r"<[^>]+>", " ", html)
        return re.sub(r"\s+", " ", plain).strip()
    return "\n".join(lines)
