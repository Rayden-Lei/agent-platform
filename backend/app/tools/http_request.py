"""按参数声明的位置拼一次 HTTP 请求（docs/15 RS-07）：路径、查询参数、请求头、请求体各放各的。

纯函数，不发请求、不碰凭据；鉴权与发送在 executor._execute_http。
没有任何参数写位置时走原来的规则：GET 全部放查询参数，其他方法全部作为 JSON 请求体（没有参数也发 {}）。
"""
import json
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote, urlsplit, urlunsplit

from app.tools.schema import ToolParameters

PLACEHOLDER_RE = re.compile(r"\{([^{}/]+)\}")


@dataclass
class RequestParts:
    url: str
    query: dict = field(default_factory=dict)
    headers: dict[str, str] = field(default_factory=dict)
    body: Any = None
    has_body: bool = False


def path_placeholders(url: str) -> set[str]:
    """请求地址路径部分里的 {占位符}。只看路径：主机名由工具配置决定，不能让模型通过参数改掉。"""
    return set(PLACEHOLDER_RE.findall(urlsplit(url).path))


def _as_text(value: Any) -> str:
    """路径与请求头只能放文本：布尔写成 true / false，数组用逗号连接（OpenAPI 的 simple 风格），对象写成 JSON。"""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        return ",".join(_as_text(v) for v in value)
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def _query_value(value: Any) -> Any:
    """数组重复同名参数（httpx 对列表就是这么发的），对象写成 JSON，标量交给 httpx。"""
    if isinstance(value, list):
        return [_as_text(v) for v in value]
    return _as_text(value) if isinstance(value, dict) else value


def _fill_path(url: str, values: dict[str, Any]) -> str:
    """把路径里的占位符换成参数值。值一律转义，斜杠也转：否则模型传 "1/../admin" 就能打到别的接口。"""
    parts = urlsplit(url)

    def replace(match: re.Match) -> str:
        name = match.group(1)
        if name not in values:
            return match.group(0)
        text = _as_text(values[name])
        # "." 与 ".." 转义后仍是原样，会被当成目录跳转；空值会拼出 //
        if text.strip() in ("", ".", ".."):
            raise ValueError(f"路径参数 {name} 的值 {text!r} 不能用在地址里")
        return quote(text, safe="")

    return urlunsplit(parts._replace(path=PLACEHOLDER_RE.sub(replace, parts.path)))


def build_request(method: str, url: str, parameters: ToolParameters, args: dict) -> RequestParts:
    """把校验过的参数分到请求的各个位置。参数值不能用在地址里时抛 ValueError。"""
    props = parameters.properties
    fallback = "query" if method == "GET" else "body"
    out = RequestParts(url=url)
    path: dict[str, Any] = {}
    fields: dict[str, Any] = {}
    for name, value in args.items():
        prop = props.get(name)
        location = (prop.location if prop else None) or fallback
        wire = (prop.remote_name if prop else None) or name
        if location == "path":
            path[wire] = value
        elif location == "query":
            out.query[wire] = _query_value(value)
        elif location == "header":
            out.headers[wire] = _as_text(value)
        elif location == "whole_body":
            out.body, out.has_body = value, True
        else:
            fields[wire] = value
    if path:
        out.url = _fill_path(url, path)
    if not out.has_body:
        # 声明了请求体字段就一定带请求体，哪怕模型一个都没传；只声明了路径 / 查询参数的 DELETE 之类不该多出一个 {}
        located = any(p.location for p in props.values())
        declares_body = any((p.location or fallback) == "body" for p in props.values()) if located else method != "GET"
        if fields or declares_body:
            out.body, out.has_body = fields, True
    return out
