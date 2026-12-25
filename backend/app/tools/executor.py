import asyncio
import base64
import inspect
import json
import logging
from collections.abc import Callable
from urllib.parse import quote

import httpx

from app.core import http as http_util
from app.core.exceptions import BizError
from app.core.security import decrypt_secret
from app.db.models import Tool
from app.services.middleware import ToolPermissionMiddleware, run_acting
from app.tools import call_log
from app.tools.builtin import BUILTIN_TOOLS, BuiltinTool
from app.tools.http_request import build_request
from app.tools.permission import ToolCallContext
from app.tools.schema import parse_parameters, restore_degraded

# 单次工具返回的字符上限：一条结果会进模型上下文并落库，不设限时对方返回几十 MB
# 就能把这轮对话和数据库一起撑爆（内置 http_request 早就有 max_bytes，这里补齐）
MAX_RESPONSE_CHARS = 100_000

logger = logging.getLogger(__name__)


async def execute_tool(tool: Tool, arguments: dict, ctx: ToolCallContext | None = None) -> dict:
    """工具执行入口，也是闸门的唯一入口：所有来源（对话 / 工作流 / 工具页测试 / 定时任务）
    都必须走这里，先过中间件再分发（docs/16 P1 第 3 步）。

    把闸门收在这一层而不是 `_execute_http` 里，是因为 LangChain 包装出来的工具原本直调
    `_execute_http`、工作流与工具页直调 `execute_tool`——两条入口各判一次，规则迟早走偏。
    现在中间件是唯一判定点，`_execute_http` 只负责"怎么发请求"。

    - builtin：按名字从内置工具目录（tools/builtin.py）取实现
    - 其他（http）：按 tool.config 调用外部 HTTP 接口
    返回统一 dict（{"result": ...} 或 {"error": ...}），调用方不感知底层差异；本函数为 async。
    ctx 是调用来源与留痕信息；不传时按未知来源处理（白名单判定照走）。
    每次调用（含被闸门拒绝、中途取消的）都在 tool_calls 留一行（docs/15 RS-09）。
    """
    call = ctx or ToolCallContext(tool=tool, source="unknown")
    recorder = call_log.CallRecorder(call, arguments, _scrubber(tool))
    try:
        result = await run_acting([ToolPermissionMiddleware()], call, lambda: _dispatch(tool, arguments))
    except BaseException as e:
        # 用户中途停止对话时这里收到的是取消信号，不能再等写库，交给线程池自己写完
        reason = "调用被中断" if isinstance(e, asyncio.CancelledError) else f"{type(e).__name__}: {e}"
        asyncio.get_running_loop().run_in_executor(None, call_log.save, recorder.abort(reason))
        raise
    await asyncio.to_thread(call_log.save, recorder.finish(result))
    return result


async def _dispatch(tool: Tool, arguments: dict) -> dict:
    """闸门放行之后才走这里：只按类型分发，不再做任何判定。"""
    if tool.type == "builtin":
        return await execute_builtin(tool.name, arguments, tool)
    if tool.type == "mcp":
        return await _execute_mcp(tool, arguments)
    return await _execute_http(tool, arguments)


async def _call_builtin(spec: BuiltinTool, args: dict, tool: Tool | None = None) -> dict:
    """按声明把参数喂给实现：多余的键丢掉、缺的键用默认值，避免模型多传一个字段就报 TypeError。

    带 * 的仅关键字参数由这里注入，不走模型输入：
      config  —— 工具行自己的配置（tools.config），配置属于工具不属于系统
      api_key —— 工具行加密保存的凭据（tools.secret_enc），解密后才给实现用
    """
    sig = inspect.signature(spec.run)
    injected = {}
    if "config" in sig.parameters:
        injected["config"] = (tool.config or {}) if tool is not None else {}
    if "api_key" in sig.parameters:
        enc = getattr(tool, "secret_enc", None) if tool is not None else None
        injected["api_key"] = decrypt_secret(enc) if enc else ""
    kwargs = {}
    for pname, param in sig.parameters.items():
        if param.kind is inspect.Parameter.KEYWORD_ONLY and pname in injected:
            kwargs[pname] = injected[pname]
            continue
        if pname in args:
            kwargs[pname] = args[pname]
        elif param.default is inspect.Parameter.empty:
            return {"error": f"缺少必填参数：{pname}"}
    return await spec.run(**kwargs) if spec.is_async else spec.run(**kwargs)


async def execute_builtin(name: str, args: dict, tool: Tool | None = None) -> dict:
    """执行内置工具。对话装配、工具页测试、工作流工具节点共用；参数错误与执行失败一律返回 {"error": ...} 而不抛异常。"""
    spec = BUILTIN_TOOLS.get(name)
    if spec is None:
        return {"error": f"unknown builtin tool: {name}"}
    try:
        return await _call_builtin(spec, args, tool)
    except Exception as e:
        logger.exception("内置工具 %s 执行失败：args=%r", name, args)
        return {"error": f"工具执行失败：{e}"}


async def _execute_http(tool: Tool, args: dict) -> dict:
    """按工具配置调用外部 HTTP 接口。**不做闸门判定**——调用方必须是 execute_tool（已过中间件）。

    - 参数按声明里的位置放进路径 / 查询参数 / 请求头 / 请求体；没写位置的，GET 走 query，其他方法作为 JSON body
    - 响应优先按 JSON 解析返回；非 JSON（纯文本/HTML）按 {"result": 文本} 返回
    - 网络/HTTP 错误不抛出，返回 {"error": ...} 并记日志，交由上层（工作流/Agent）继续处理
    """
    cfg = tool.config or {}
    method = str(cfg.get("method") or "POST").upper()
    url = cfg.get("url")
    timeout = tool.timeout or 30
    if not url:
        return {"error": "工具未配置 URL"}
    try:
        auth_headers, auth_params, secret = _auth_parts(tool)
    except BizError:
        logger.warning("HTTP 工具凭据无法解密 tool=%s auth=%s", tool.name, (tool.auth or {}).get("type"))
        return {"error": "工具凭据无法解密（加密密钥可能已更换），请在工具页重新填写凭据"}
    try:
        parts = build_request(method, url, parse_parameters(cfg), restore_degraded(tool, args))
    except ValueError as e:  # 参数值不能用在地址里，或库里的声明不合法（ValidationError 也是 ValueError）
        logger.warning("HTTP 工具请求拼装失败 tool=%s：%s", tool.name, e)
        return {"error": f"参数无法用于请求：{e}"}
    headers = _merge_headers(cfg.get("headers") or {}, parts.headers, auth_headers)
    try:
        # trust_env 按目标地址算：管理员可以把工具指向 127.0.0.1 上的内网服务，
        # 而 macOS 上系统代理（Clash）即使没有 proxy 环境变量也会被 httpx 读到，
        # 那种调用会被代理拦成 502（表现为"目标服务挂了"，但地址完全正确）。
        async with http_util.async_client(url, timeout) as client:
            body_kwargs = {"json": parts.body} if parts.has_body else {}
            # 自己并查询参数，不用 params=：httpx 收到 params 会把地址里自带的那些（?v=1）整个换掉（2026-12-25 前就是这么丢的）
            target = httpx.URL(parts.url).copy_merge_params({**parts.query, **auth_params})
            resp = await client.request(method, target, headers=headers, **body_kwargs)
            resp.raise_for_status()
            # 返回体上限：一条工具结果会进模型上下文与落库，不设限时对方返回几十 MB 就能
            # 把这轮对话和数据库一起撑爆。超限按字符截断并明确告知模型"还有更多"。
            body = resp.text[:MAX_RESPONSE_CHARS]
            truncated = len(resp.text) > MAX_RESPONSE_CHARS
            try:
                parsed = json.loads(body) if body else {}
            except json.JSONDecodeError:
                # 对方返回的不是 JSON（纯文本/HTML），按文本返回是预期行为
                return {"result": body + ("…（已截断）" if truncated else "")}
            # **顶层必须是对象**：工作流引擎直接 result.get("denied")，返回数组或标量会 AttributeError
            # 把整条运行搞挂。这不是对方"错"，OpenAI 风格的接口约定就是对象；但仍然要兜住。
            if not isinstance(parsed, dict):
                return {"result": parsed}
            if truncated:
                parsed["_truncated"] = True
                parsed["_note"] = f"响应超过 {MAX_RESPONSE_CHARS} 字符已截断，原文 {len(resp.text)} 字符"
            return parsed
    except httpx.HTTPError as e:
        # httpx 的错误文案带完整地址，查询参数里的凭据会跟着进日志与工具结果（结果会回给模型、显示在对话里），先打码
        message = _scrub(str(e), secret)
        logger.warning("HTTP 工具调用失败 tool=%s method=%s url=%s error=%s", tool.name, method, url, message)
        return {"error": message}
    except Exception as e:
        message = _scrub(str(e), secret)
        if secret:  # 带凭据时不打堆栈：异常链里可能有含凭据的地址，只记打码后的文案
            logger.error("HTTP 工具执行异常 tool=%s method=%s url=%s error=%s: %s", tool.name, method, url, type(e).__name__, message)
        else:
            logger.exception("HTTP 工具执行异常 tool=%s method=%s url=%s", tool.name, method, url)
        return {"error": message}


async def _execute_mcp(tool: Tool, args: dict) -> dict:
    """按工具行所属的 MCP 服务器调远端 tools/call（docs/17 §5）。**不做闸门判定**——调用方必须是 execute_tool。

    每次调用新建连接（不做长连接池，§5.3 第 2 条）：MCP 会话要 initialize 握手，
    池化会引入超时与重连状态机。代价是每次多一次握手 RTT。

    远端不可达 / 协议错一律返回 {"error": ...} 而不抛异常：抛出去会让整轮对话失败，
    而模型看到错误还能换个做法（与 HTTP 工具、技能脚本同一处理）。

    服务器行必须现查：地址、凭据、allowed_hosts 都在 mcp_servers 那一行上，
    工具行只记 mcp_server_id。用独立 session 查，不复用调用方的（这是执行期，不该改动调用方事务）。
    """
    from app.db.session import SessionLocal
    from app.mcp import client
    from app.services.mcp_service import build_call_args

    try:
        args = build_call_args(tool, args)
    except ValueError as e:
        # 参数不符合声明：回给模型让它自己纠正，不中断这一轮
        logger.warning("MCP 工具参数校验失败 tool=%s：%s", tool.name, e)
        return {"error": str(e)}

    if not tool.mcp_server_id:
        return {"error": f"MCP 工具 {tool.name} 没有关联服务器"}
    if not tool.remote_name:
        return {"error": f"MCP 工具 {tool.name} 缺少远端工具名"}

    db = SessionLocal()
    try:
        from app.db.models import McpServer

        server = db.get(McpServer, tool.mcp_server_id)
        if server is None:
            return {"error": f"MCP 工具 {tool.name} 的服务器已被删除"}
        if not server.is_enabled:
            return {"error": f"MCP 服务器 {server.name} 已停用"}
        secret = decrypt_secret(server.secret_enc) if server.secret_enc else None
        url, transport, headers = server.url, server.transport, server.headers or {}
        server_name = server.name
    finally:
        db.close()

    logger.info("MCP 调用 server=%s tool=%s remote=%s", server_name, tool.name, tool.remote_name)
    return await client.call(url, transport, headers, secret, float(tool.timeout or 30), tool.remote_name, args)


def _auth_parts(tool: Tool) -> tuple[dict, dict, str | None]:
    """按工具的鉴权配置解密凭据，组装要加的请求头与查询参数（docs/15 RS-06）。返回 (请求头, 查询参数, 凭据明文)。
    凭据解密失败抛 BizError（AES_KEY 换过），由调用方转成工具错误。"""
    auth = tool.auth or {}
    kind = auth.get("type") or "none"
    # 先取到局部变量再判空：属性访问的收窄在不同类型检查器下不稳定，局部变量收窄是确定的
    secret_enc = tool.secret_enc
    if kind == "none" or secret_enc is None:
        return {}, {}, None
    secret = decrypt_secret(secret_enc)
    if kind == "bearer":
        return {"Authorization": f"Bearer {secret}"}, {}, secret
    if kind == "basic":
        return {"Authorization": "Basic " + base64.b64encode(secret.encode("utf-8")).decode("ascii")}, {}, secret
    if auth.get("location") == "query":
        return {}, {auth.get("name") or "api_key": secret}, secret
    return {auth.get("name") or "X-API-Key": secret}, {}, secret


def _merge_headers(*layers: dict) -> dict:
    """合并请求头，后面的盖掉前面的。请求头不分大小写，按原样合并会让同一个头以两种写法各发一份。"""
    merged: dict = {}
    for layer in layers:
        names = {str(k).lower() for k in layer}
        merged = {k: v for k, v in merged.items() if str(k).lower() not in names} | layer
    return merged


def _scrub(text: str, secret: str | None) -> str:
    """把文本里的凭据换成 ***（原样与 URL 编码后的两种写法都换）。"""
    if not secret:
        return text
    return text.replace(secret, "***").replace(quote(secret, safe=""), "***")


def _scrubber(tool: Tool) -> Callable[[str], str]:
    """给留痕用的打码函数：换掉这个工具的凭据，连同 Basic 鉴权实际发出去的 base64 写法。
    凭据解不开时原样返回 —— 那种工具发不出请求，结果里也就不会有凭据。"""
    if not tool.secret_enc:
        return lambda text: text
    try:
        secret = decrypt_secret(tool.secret_enc)
    except BizError:
        return lambda text: text
    encoded = base64.b64encode(secret.encode("utf-8")).decode("ascii")
    return lambda text: _scrub(_scrub(text, secret), encoded)
