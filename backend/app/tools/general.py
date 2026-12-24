"""内置工具的实现：时间与计算、文本、编码、随机、JSON 取值、HTTP 请求、联网搜索。
有哪些工具、给模型看的说明与参数声明在 tools/builtin.py。

设计原则（都是踩过的坑）：
- 不抛异常给模型看堆栈：可预期的输入错误一律返回 {"error": "人话"}，让模型自己纠正
- 有资源上限：输入长度、返回体积、并发与超时都设死，别让一次调用拖垮后端
- 不发 IO 到不该去的地方：HTTP 请求与联网搜索都有域名白名单，默认拒绝内网地址
"""
from __future__ import annotations

import base64
import binascii
import json
import logging
import random
import re
from datetime import datetime
from urllib.parse import urlsplit

import httpx

from app.config import settings
from app.core import http as http_util
from app.core import outbound
from app.tools.calculator import safe_eval

logger = logging.getLogger(__name__)

# ---- 通用上限：模型生成的参数不可信，全部按最坏情况设 ----
TEXT_MAX_CHARS = 100_000          # 文本统计的输入上限（纯保护性，不开放配置）
JSON_MAX_BYTES = 1_000_000        # json_query 的输入上限（同上）

# 各工具自己的配置默认值。**配置属于工具，不属于系统**：
# 存在 tools.config（非敏感项）与 tools.secret_enc（密钥），在工具页按工具单独改。
# 这里的默认值只在工具行没有对应键时兜底，改了 .env 不生效——.env 只提供一份初始值。
TOOL_CONFIG_DEFAULTS: dict[str, dict] = {
    "web_search": {
        "endpoint": "https://api.wsa.cloud.tencent.com/SearchPro",
        "default_limit": 5,
        "max_limit": 10,
        "timeout": 20,
    },
    "http_request": {
        "allowed_hosts": "",
        "timeout": 20,
        "max_bytes": 200_000,
    },
}


def tool_config(name: str, config: dict | None, key: str) -> object:
    """取某个工具自己的配置项**原始值**：工具行里的值优先，没有则用 TOOL_CONFIG_DEFAULTS 兜底。

    配置随工具行走（tools.config），因此同一平台上的两个 web_search 工具可以指向
    不同的搜索服务；不是全局一份。

    返回的是未经校验的原始值：页面上存下来的是字符串，库里的历史行也可能是数字，
    键没在 TOOL_CONFIG_DEFAULTS 里声明时是 None。要参与计算一律用下面三个取用函数，
    别自己对返回值做 float() / int()——那正是配置缺失时抛 TypeError 的来源。
    """
    conf = config or {}
    if key in conf and conf[key] not in (None, ""):
        return conf[key]
    return TOOL_CONFIG_DEFAULTS.get(name, {}).get(key)


def _as_int(raw: object) -> int | None:
    """把配置里的原始值收敛成整数；转不出来返回 None，兜底交给调用处。"""
    if isinstance(raw, (int, float, str)):
        try:
            return int(raw)
        except (TypeError, ValueError):
            return None
    return None


def _as_float(raw: object) -> float | None:
    """把配置里的原始值收敛成小数，语义同 _as_int。"""
    if isinstance(raw, (int, float, str)):
        try:
            return float(raw)
        except (TypeError, ValueError):
            return None
    return None


def tool_config_str(name: str, config: dict | None, key: str) -> str:
    """取文本配置项：工具行里的值优先，没有则用默认值（缺省是空串）。"""
    raw = tool_config(name, config, key)
    if isinstance(raw, str):
        return raw
    return "" if raw is None else str(raw)


def tool_config_int(name: str, config: dict | None, key: str) -> int:
    """取整数配置项。页面表单存下来的值是字符串（"30"），历史行里也见过数字，两种都认。

    真转不出来说明配置被写坏了：退回 TOOL_CONFIG_DEFAULTS 并留日志——调用处要的是一个
    确定的数，不该因为一处坏配置在请求路径上抛 TypeError / ValueError。
    """
    raw = tool_config(name, config, key)
    value = _as_int(raw)
    if value is not None:
        return value
    default = _as_int(tool_config(name, None, key)) or 0
    logger.warning("工具配置 %s.%s 不是整数：%r，改用默认值 %s", name, key, raw, default)
    return default


def tool_config_float(name: str, config: dict | None, key: str) -> float:
    """取小数配置项，语义同 tool_config_int。"""
    raw = tool_config(name, config, key)
    value = _as_float(raw)
    if value is not None:
        return value
    default = _as_float(tool_config(name, None, key)) or 0.0
    logger.warning("工具配置 %s.%s 不是小数：%r，改用默认值 %s", name, key, raw, default)
    return default


def _err(message: str) -> dict:
    return {"error": message}


# --------------------------------------------------------------------------- 时间与计算

def current_time() -> dict:
    """当前日期和时间（ISO 格式）。"""
    return {"result": datetime.now().isoformat()}


def calculator(expression: str) -> dict:
    """算式求值；非法、除零、超限都作为错误回给模型让它自己纠正，同时留痕：模型反复传错格式时能被发现。"""
    try:
        return {"result": safe_eval(expression)}
    except Exception as e:
        logger.warning("计算器工具执行失败：expression=%r error=%s", expression, e)
        return _err(f"计算错误: {e}")


# --------------------------------------------------------------------------- 文本

def text_stats(text: str) -> dict:
    """统计文本的字符数、词数、行数。

    中文按字计、英文按词计：单纯按空格切词对中文毫无意义（整段会算成 1 个词），
    所以分别给出 char_count（含空白）与 word_count（英文词 + 中文按字）。
    """
    if not isinstance(text, str):
        return _err("text 必须是字符串")
    if len(text) > TEXT_MAX_CHARS:
        return _err(f"文本过长（{len(text)} 字，上限 {TEXT_MAX_CHARS} 字）")

    chars_no_space = len(re.sub(r"\s", "", text))
    # 中文按字算，英文按空格切词；两者相加是"词数"最贴近直觉的近似
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    latin_words = len(re.findall(r"[A-Za-z0-9_]+", text))
    return {
        "char_count": len(text),
        "char_count_no_space": chars_no_space,
        "word_count": cjk + latin_words,
        "line_count": text.count("\n") + 1 if text else 0,
    }


# --------------------------------------------------------------------------- 随机

def random_int(min_value: int = 1, max_value: int = 100) -> dict:
    """生成 [min, max] 闭区间内的随机整数。"""
    try:
        lo, hi = int(min_value), int(max_value)
    except (TypeError, ValueError):
        return _err("min 与 max 必须是整数")
    if lo > hi:
        return _err(f"min({lo}) 不能大于 max({hi})")
    # 区间过大时 random.randint 本身没问题，但结果没意义；给个宽松上限挡住误用
    if hi - lo > 10**12:
        return _err("区间过大（上限 1e12）")
    return {"result": random.randint(lo, hi)}


def random_choice(items: str) -> dict:
    """从若干选项里随机挑一个。items 用换行或英文逗号分隔。"""
    if not isinstance(items, str) or not items.strip():
        return _err("items 不能为空，用换行或逗号分隔候选项")
    parts = [p.strip() for p in re.split(r"[\n,]", items) if p.strip()]
    if not parts:
        return _err("没有解析出任何候选项")
    if len(parts) > 1000:
        return _err(f"候选项过多（{len(parts)} 个，上限 1000）")
    return {"result": random.choice(parts)}


# --------------------------------------------------------------------------- 编码

def base64_encode(text: str) -> dict:
    """把文本按 UTF-8 编码成 base64。"""
    if not isinstance(text, str):
        return _err("text 必须是字符串")
    if len(text) > TEXT_MAX_CHARS:
        return _err(f"文本过长（上限 {TEXT_MAX_CHARS} 字）")
    return {"result": base64.b64encode(text.encode("utf-8")).decode("ascii")}


def base64_decode(encoded: str) -> dict:
    """把 base64 解回文本（按 UTF-8）。"""
    if not isinstance(encoded, str):
        return _err("encoded 必须是字符串")
    raw = re.sub(r"\s", "", encoded)
    try:
        data = base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError) as e:
        return _err(f"不是合法的 base64：{e}")
    try:
        return {"result": data.decode("utf-8")}
    except UnicodeDecodeError:
        # 二进制内容解不成文本：给出长度而不是抛错，模型可以据此判断"这不是文本"
        return _err(f"解码成功但内容不是 UTF-8 文本（{len(data)} 字节）")


# --------------------------------------------------------------------------- JSON

_PATH_SEG = re.compile(r"\.?([^.[\]]+)|\[(\d+)\]")


def json_query(json_text: str, path: str) -> dict:
    """按点路径从 JSON 里取值，如 data.items[0].name。

    路径语法：a.b.c 取嵌套字段，a[0] 取数组下标。空路径返回整个文档。
    """
    if not isinstance(json_text, str):
        return _err("json 必须是字符串")
    if len(json_text.encode("utf-8", errors="replace")) > JSON_MAX_BYTES:
        return _err(f"JSON 过大（上限 {JSON_MAX_BYTES // 1000} KB）")
    try:
        doc = json.loads(json_text)
    except json.JSONDecodeError as e:
        return _err(f"不是合法 JSON：{e}")

    cur = doc
    for seg, idx in _PATH_SEG.findall(path or ""):
        if idx:
            if not isinstance(cur, list):
                return _err(f"路径 {path} 在 {seg or idx} 处期望数组，实际是 {type(cur).__name__}")
            i = int(idx)
            if i >= len(cur):
                return _err(f"路径 {path} 的下标 {i} 越界（数组长度 {len(cur)}）")
            cur = cur[i]
        else:
            if not isinstance(cur, dict):
                return _err(f"路径 {path} 在 {seg} 处期望对象，实际是 {type(cur).__name__}")
            if seg not in cur:
                return _err(f"路径 {path} 的字段 {seg} 不存在，可用字段：{sorted(cur)[:20]}")
            cur = cur[seg]
    return {"result": cur}


# --------------------------------------------------------------------------- HTTP

# 内网地址段与白名单匹配规则统一在 app.core.outbound（原先这里、permission.py、skill_github.py 各有一份，
# 而工作流 HTTP 节点一份都没有 —— 那就是 2026-11-14 审计出来的 SSRF 洞）。
# 2026-11-18 收口：连"内置工具自己那份 DNS/内网判定"也删掉了，一律调 outbound.check_host，
# 两份实现分叉正是 http_request 302 绕过（只校验首跳）的成因。


def _host_allowed(host: str, allowed: str = "") -> tuple[bool, str]:
    """域名白名单 + 内网地址拦截。allowed 是这个**工具自己的能力配置**（逗号分隔）。

    白名单为空时**只拦内网**、放行公网：让工具开箱可用。
    配了白名单则严格按白名单（支持 *.example.com 后缀通配）。

    **与 tools/permission.check 的"空名单 = 拒绝"不是矛盾，是两层不同的东西**，
    这一点以前没写清楚，容易被当成 bug：

    - 这一层是 `type=builtin` 的能力配置。内置工具在 permission.check 里第 2 步就
      `return "allow"`（它们没有"工具行地址"可查，闸门那套 `config.url` + `allowed_hosts`
      对它们不适用），所以**内置 http_request 是自己管自己的出站安全**：
      强制 DNS 解析后拦内网段（防止 `http://127.0.0.1` 换个域名绕过），
      管理员想进一步收窄就显式填白名单。
    - `permission.check` 那一层管的是**工具行**（`type=http` / `mcp`）的目标地址：地址写在
      工具配置里、由管理员填，模型改不了；空名单等于闸门不存在，所以拒绝。

    两者对空的处理相反，是因为**默认值的安全性不同**：内置工具默认"公网可达但碰不到内网"
    已经是安全的下限；工具行的地址是任意 URL，没有白名单就无从判断。

    **实现只剩一层**：判定全部委托给 app.core.outbound（DNS 解析 + 内网段 + 白名单匹配），
    这里只把它的异常翻译成工具层统一的 (ok, reason)。以前这里是第二份 DNS/内网判定代码，
    与 outbound 各写一遍 —— 同步版修了、异步版忘了修，正是 2026-11-18 那个 302 绕过洞的成因。
    """
    allow = [p.strip() for p in (allowed or "").split(",") if p.strip()]
    try:
        # None = 只拦内网放行公网（内置工具的开箱默认）；非空列表 = 严格白名单
        outbound.check_host(host, allow or None)
    except outbound.OutboundBlocked as e:
        return False, str(e)
    return True, ""


def _pattern_matches(host: str, pattern: str) -> bool:
    """单个白名单项与主机的匹配。规则已统一到 app.core.outbound.pattern_matches。

    allowed_hosts 在项目里有两种用法（工具行的执行闸门、内置 http_request 的能力配置），
    同一个键名两处理解不同就会静默失效：管理员按文档填了，在 A 处生效、B 处不生效且不报错。
    三种写法：精确 `api.example.com`；隐式后缀（同时覆盖 `v2.api.example.com`）；
    显式通配 `*.openai.com`（不含根域本身，与 TLS 通配证书语义一致）。
    """
    return outbound.pattern_matches(host, pattern)


async def http_request(url: str, method: str = "GET", headers: str = "", body: str = "",
                       *, config: dict | None = None) -> dict:
    """发起一次 HTTP 请求。config 是这个工具自己的配置行（tools.config）。

    headers 是 JSON 对象字符串（如 {"Accept": "application/json"}），body 是原样发送的文本。
    返回状态码、响应头与响应体；响应体超过上限会截断并标注。
    """
    if not isinstance(url, str) or not url.strip():
        return _err("url 不能为空")
    parts = urlsplit(url.strip())
    if parts.scheme not in ("http", "https"):
        return _err("只支持 http / https")
    ok, reason = _host_allowed(parts.hostname or "", tool_config_str("http_request", config, "allowed_hosts"))
    if not ok:
        logger.warning("http_request 拒绝访问：url=%r reason=%s", url[:200], reason)
        return _err(reason)

    hdrs: dict[str, str] = {}
    if headers and headers.strip():
        try:
            parsed = json.loads(headers)
        except json.JSONDecodeError:
            return _err("headers 必须是 JSON 对象字符串，如 {\"Accept\": \"application/json\"}")
        if not isinstance(parsed, dict):
            return _err("headers 必须是 JSON 对象")
        hdrs = {str(k): str(v) for k, v in parsed.items()}

    m = (method or "GET").strip().upper()
    if m not in ("GET", "POST", "PUT", "DELETE", "PATCH", "HEAD"):
        return _err(f"不支持的方法：{m}")

    timeout = tool_config_float("http_request", config, "timeout")
    try:
        # 走公共出站闸门：手工跟重定向并**逐跳**复核目标主机。
        # 不能用 follow_redirects=True —— 首跳过了白名单，对方 302 到 169.254.169.254 就绕过了全部检查。
        resp = await outbound.arequest_with_checked_redirects(
            url.strip(),
            allowed=[p.strip() for p in tool_config_str("http_request", config, "allowed_hosts").split(",") if p.strip()] or None,
            method=m,
            timeout=timeout,
            headers=hdrs,
            content=body or None,
        )
    except outbound.OutboundBlocked as e:
        # 重定向跳到了不该去的地方：这与首跳被拒同等对待，都要能追到日志
        logger.warning("http_request 拒绝跟随重定向：url=%r reason=%s", url[:200], e)
        return _err(str(e))
    except httpx.TimeoutException:
        return _err(f"请求超时（{timeout:.0f}s）")
    except httpx.HTTPError as e:
        logger.warning("http_request 请求失败：url=%r error=%s", url[:200], e)
        return _err(f"请求失败：{type(e).__name__}: {e}")

    max_bytes = tool_config_int("http_request", config, "max_bytes")
    raw = resp.content[:max_bytes]
    truncated = len(resp.content) > max_bytes
    try:
        text = raw.decode(resp.encoding or "utf-8", errors="replace")
    except (LookupError, UnicodeDecodeError):
        text = raw.decode("utf-8", errors="replace")
    return {
        "status": resp.status_code,
        "headers": dict(list(resp.headers.items())[:30]),
        "body": text,
        "truncated": truncated,
    }


# --------------------------------------------------------------------------- 联网搜索

def web_search(query: str, limit: int = 0, *, config: dict | None = None, api_key: str = "") -> dict:
    """用腾讯云 SearchPro 搜索网页。config / api_key 都来自这个工具自己的行。

    协议照 wechat-ai/searchpro（POST /SearchPro，Bearer 鉴权），但不依赖那个项目。
    limit 传 0 表示用工具配置里的默认条数。
    """
    q = (query or "").strip()
    if not q:
        return _err("query 不能为空")
    if len(q) > 2000:
        return _err(f"关键词过长（{len(q)} 字，上限 2000）")

    # 地址、密钥、条数、超时全部来自这个工具自己的配置（工具页可改，下一次调用即生效）
    key = (api_key or "").strip()
    if not key:
        return _err("联网搜索未配置 API Key：去「工具」页编辑 web_search 填上，或在本机 .env 设置 SEARCHPRO_KEY 后新建工具")
    endpoint = tool_config_str("web_search", config, "endpoint").strip()
    if not endpoint:
        return _err("联网搜索未配置接口地址：去「工具」页编辑 web_search 填写")

    max_limit = tool_config_int("web_search", config, "max_limit")
    default_limit = tool_config_int("web_search", config, "default_limit")
    want = int(limit) if str(limit or "").strip() not in ("", "0") else default_limit
    n = max(1, min(want, max_limit))

    timeout = tool_config_float("web_search", config, "timeout")
    payload = {"Query": q}
    try:
        # 走统一构造：管理员可能把搜索服务指向内网自建端点，回环/内网地址不该被系统代理劫持
        with http_util.sync_client(endpoint, timeout) as client:
            resp = client.post(
                endpoint,
                json=payload,
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            )
    except httpx.TimeoutException:
        return _err(f"搜索超时（{timeout:.0f}s）")
    except httpx.HTTPError as e:
        logger.warning("web_search 请求失败：query=%r error=%s", q[:80], e)
        return _err(f"搜索请求失败：{type(e).__name__}: {e}")

    if resp.status_code != 200:
        return _err(f"搜索接口返回 HTTP {resp.status_code}：{resp.text[:200]}")

    try:
        data = resp.json()
    except json.JSONDecodeError:
        return _err(f"搜索接口返回的不是 JSON：{resp.text[:200]}")

    body = data.get("Response") if isinstance(data.get("Response"), dict) else data
    err = body.get("Error")
    if isinstance(err, dict):
        return _err(f"搜索失败：{err.get('Code')} {err.get('Message')}")

    raw_pages = body.get("Pages")
    if not isinstance(raw_pages, list):
        return _err("搜索接口没有返回 Pages 字段")

    results = []
    for item in raw_pages[:n]:
        # Pages 元素历史上是"JSON 字符串套 JSON"，这里两种形态都兼容
        if isinstance(item, str):
            try:
                item = json.loads(item)
            except json.JSONDecodeError:
                continue
        if not isinstance(item, dict):
            continue
        results.append({
            "title": str(item.get("title") or ""),
            "url": str(item.get("url") or ""),
            "site": str(item.get("site") or ""),
            "date": str(item.get("date") or ""),
            "score": item.get("score"),
            "passage": str(item.get("passage") or "")[:500],
        })
    return {"query": q, "count": len(results), "results": results}
