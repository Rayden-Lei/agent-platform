"""把接口文档里的每个接口变成一份 HTTP 工具草稿（docs/15 RS-07，FR-089）。纯函数，不查库、不发请求。

怎么对应：
- 路径 / 查询 / 请求头参数各成一个工具参数，记下位置；请求体的每个字段也各成一个参数
- 数组与对象做不了工具参数（声明只有标量），降级成"传 JSON 文本、发送前还原"，说明里写清里面有哪些字段
- 请求体不是对象、或字段多到放不下时，整个请求体作为一个参数
- 做不了的（表单、上传文件、必填参数太多）标出原因，不悄悄丢掉
"""
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from pydantic import ValidationError

from app.tools.http_request import path_placeholders
from app.tools.openapi_doc import SCALAR_KINDS, ApiDoc, OpenApiError, Shape, clean_text
from app.tools.schema import MAX_PROPERTIES, ToolParameters, format_validation_error, param_name_error

METHODS = ("get", "post", "put", "patch", "delete")
# 一份文档最多列多少个接口；再多页面也没法挑，应当先拆文档
MAX_OPERATIONS = 500
# 模型 API 对函数名的限制：字母数字下划线连字符，最长 64（库里的上限是 128，这里按更严的来）
TOOL_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
TOOL_NAME_MAX = 64
# 说明会进提示词，过长既费 token 又稀释重点
DESCRIPTION_MAX = 1024
PARAM_DESCRIPTION_MAX = 500
ENUM_MAX = 50
OUTLINE_FIELDS = 12
# 规范规定这三个请求头不该写成参数（由客户端按内容类型与鉴权决定），写了也要忽略
IGNORED_HEADERS = ("accept", "content-type", "authorization")
# 请求头参数名含这些词的当凭据，与 tool_service.SECRET_HEADER_MARKERS 同口径
SECRET_MARKERS = ("cookie", "token", "key", "secret")
KIND_LABEL = {"string": "文本", "number": "数值", "integer": "整数", "boolean": "布尔", "object": "对象", "array": "数组", "any": "任意"}


@dataclass
class Operation:
    """一个接口的草稿。error 非空表示导入不了；server 是接口自己声明的服务地址，没有就用文档统一的。"""

    key: str
    method: str
    path: str
    name: str
    description: str
    tags: list[str] = field(default_factory=list)
    server: str | None = None
    parameters: dict = field(default_factory=lambda: {"type": "object", "properties": {}, "required": []})
    degraded_params: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    error: str | None = None


@dataclass
class ParsedDoc:
    title: str
    version: str
    base_url: str
    auth: dict
    notes: list[str]
    operations: list[Operation]


@dataclass
class _Param:
    """还没定名字的参数：wire 是对方接口里的名字，degraded 表示值要按 JSON 还原。"""

    wire: str
    location: str
    required: bool
    prop: dict
    degraded: bool = False


def parse(text: str) -> ParsedDoc:
    """读一份接口文档，返回标题、服务地址、鉴权建议与全部接口草稿。文档本身读不了抛 OpenApiError。"""
    doc = ApiDoc.load(text)
    info = _dict(doc.data.get("info"))
    notes: list[str] = []
    base_url = _swagger2_server(doc.data) if doc.is_swagger2 else _server_url(doc.data.get("servers"))
    if not base_url.startswith(("http://", "https://")):
        if base_url.strip("/"):
            notes.append(f"文档里的服务地址是相对路径 {base_url}，请在前面补上域名")
        base_url = ""
    auth, auth_note = _suggest_auth(doc)
    if auth_note:
        notes.append(auth_note)
    operations, skipped = _operations(doc)
    if skipped:
        notes.append(f"接口超过 {MAX_OPERATIONS} 个，后面的 {skipped} 个没有列出，请拆开文档再导入")
    return ParsedDoc(title=clean_text(info.get("title")), version=clean_text(info.get("version")),
                     base_url=base_url, auth=auth, notes=notes, operations=operations)


def _dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list:
    return value if isinstance(value, list) else []


# ---------- 服务地址与鉴权 ----------

def _server_url(servers: Any) -> str:
    """取第一个服务地址，地址里的变量（{region} 之类）用文档给的默认值填上。"""
    first = _dict(_list(servers)[0]) if _list(servers) else {}
    url = clean_text(first.get("url"))
    for name, var in _dict(first.get("variables")).items():
        url = url.replace("{" + str(name) + "}", clean_text(_dict(var).get("default")))
    return url.rstrip("/")


def _swagger2_server(data: dict) -> str:
    host, base = clean_text(data.get("host")), clean_text(data.get("basePath"))
    schemes = [s for s in _list(data.get("schemes")) if s in ("https", "http")]
    # 没写协议时按 https：写错了预览里看得见、能改，总好过默认用明文发凭据
    prefix = f"{'http' if schemes == ['http'] else 'https'}://{host}" if host else ""
    return (prefix + base).rstrip("/")


def _suggest_auth(doc: ApiDoc) -> tuple[dict, str | None]:
    """按文档声明的鉴权方式预填；拿不准的按 Bearer 填并说明。凭据永远由使用者自己填。"""
    data = doc.data
    schemes = _dict(data.get("securityDefinitions") if doc.is_swagger2 else _dict(data.get("components")).get("securitySchemes"))
    if not schemes:
        return {"type": "none"}, None
    # 全局要求里点名的优先，没有就取第一个
    wanted = [name for req in _list(data.get("security")) for name in _dict(req)]
    name = next((n for n in wanted if n in schemes), next(iter(schemes)))
    try:
        scheme = doc.deref(schemes[name])
    except OpenApiError:
        return {"type": "none"}, f"鉴权方式 {name} 读不了，请自己选"
    kind, where, param = clean_text(scheme.get("type")).lower(), clean_text(scheme.get("in")), clean_text(scheme.get("name"))
    if kind == "apikey":
        if where in ("header", "query") and param:
            return {"type": "api_key", "location": where, "name": param[:128]}, None
        return {"type": "none"}, "文档要求用 Cookie 传凭据，暂不支持"
    if kind == "basic" or (kind == "http" and clean_text(scheme.get("scheme")).lower() == "basic"):
        return {"type": "basic"}, None
    if kind == "http":
        return {"type": "bearer"}, None
    return {"type": "bearer"}, "文档用的是 OAuth 一类的登录授权，平台不会自动换取令牌，请填一个现成的长期令牌"


# ---------- 接口 ----------

def _operations(doc: ApiDoc) -> tuple[list[Operation], int]:
    """逐个接口生成草稿。一个接口处理不了只标它自己，不影响其他接口。返回（草稿, 超出上限没列出的个数）。"""
    out: list[Operation] = []
    names: set[str] = set()
    skipped = 0
    for raw_path, raw_item in doc.data["paths"].items():
        path = clean_text(raw_path)
        try:
            item = doc.deref(raw_item)
        except OpenApiError:
            item = _dict(raw_item)  # 整个路径都在别的文件里：下面没有方法可列，等于跳过
        if not path.startswith("/"):
            continue
        for method in METHODS:
            if not isinstance(item.get(method), dict):
                continue
            if len(out) >= MAX_OPERATIONS:
                skipped += 1
                continue
            op = _operation(doc, method, path, item, item[method])
            op.name = _unique(op.name, names)
            names.add(op.name)
            out.append(op)
    return out, skipped


def _operation(doc: ApiDoc, method: str, path: str, item: dict, node: dict) -> Operation:
    summary, detail = clean_text(node.get("summary")), clean_text(node.get("description"))
    description = summary if detail in ("", summary) else "。".join(x for x in (summary.rstrip("。"), detail) if x)
    op = Operation(
        key=f"{method.upper()} {path}", method=method.upper(), path=path,
        name=_tool_name(clean_text(node.get("operationId")), method, path),
        description=(description or f"{method.upper()} {path}")[:DESCRIPTION_MAX],
        tags=[t for t in (clean_text(x) for x in _list(node.get("tags"))) if t][:5],
    )
    own = _server_url(node.get("servers")) or _server_url(item.get("servers"))
    if own.startswith(("http://", "https://")):
        op.server = own
        op.notes.append(f"这个接口有自己的服务地址 {own}")
    doc.steps = 0  # 展开步数按接口算
    try:
        in_url = path_placeholders("http://x" + path)
        params = _plain_params(doc, item, node, in_url, op.notes)
        # 地址里有占位符、文档却漏了声明的，补上：不补的话请求必错
        missing = in_url - {p.wire for p in params if p.location == "path"}
        params += [_Param(wire=m, location="path", required=True, prop={"type": "string", "description": ""}) for m in sorted(missing)]
        params += _body_params(doc, node, params, op.notes)
        op.parameters, op.degraded_params = _assemble(_fit(params, op.notes))
    except OpenApiError as e:
        op.error = str(e)
    except ValidationError as e:
        op.error = f"参数声明生成不出来：{format_validation_error(e)}"
    return op


def _tool_name(operation_id: str, method: str, path: str) -> str:
    """operationId 清洗成模型 API 接受的函数名；没有、或全是中文清洗后不剩什么时，用"方法_路径"。"""
    for raw in (operation_id, f"{method}_{path.strip('/')}"):
        name = re.sub(r"[^A-Za-z0-9_-]+", "_", raw).strip("_-")[:TOOL_NAME_MAX]
        if name:
            return name
    return method


def _unique(name: str, taken: set[str]) -> str:
    n, candidate = 2, name
    while candidate in taken:
        suffix = f"_{n}"
        candidate, n = name[: TOOL_NAME_MAX - len(suffix)] + suffix, n + 1
    return candidate


# ---------- 参数 ----------

def _plain_params(doc: ApiDoc, item: dict, node: dict, in_url: set[str], notes: list[str]) -> list[_Param]:
    """路径、查询、请求头参数。写在路径上的公共参数先算，接口自己写的同名参数盖掉它；in_url 是地址里的占位符。"""
    merged: dict[tuple[str, str], dict] = {}
    for raw in _list(item.get("parameters")) + _list(node.get("parameters")):
        p = doc.deref(raw)
        name, where = clean_text(p.get("name")), clean_text(p.get("in"))
        if name and where:
            merged[(name, where)] = p
    out: list[_Param] = []
    for (name, where), p in merged.items():
        if where == "body":
            continue  # Swagger 2.0 的请求体，见 _body_params
        if where == "formData":
            raise OpenApiError("请求体是表单（formData），目前只支持 JSON")
        if where == "header" and name.lower() in IGNORED_HEADERS:
            continue
        if where == "cookie" or (where == "header" and any(m in name.lower() for m in SECRET_MARKERS)):
            notes.append(f"没有导入 {name}：看起来是凭据，请在鉴权里填")
            continue
        if where not in ("path", "query", "header"):
            notes.append(f"没有导入 {name}：不认识的参数位置 {where}")
            continue
        if where == "path" and name not in in_url:
            notes.append(f"没有导入 {name}：声明成路径参数，但地址里没有它")
            continue
        out.append(_plain_param(doc, name, where, p))
    return out


def _plain_param(doc: ApiDoc, name: str, where: str, p: dict) -> _Param:
    required = where == "path" or p.get("required") is True
    content = _dict(p.get("content"))
    if content:
        # 少见的写法：参数值本身是一段 JSON 文本，原样发出去，不能还原成对象
        shape = doc.simplify(_dict(next(iter(content.values()))).get("schema"))
        prop = {"type": "string", "description": _describe(name, p, shape, f"请传 JSON 文本{_outline(doc, shape)}")}
        return _Param(name, where, required, prop)
    shape = doc.simplify(p if doc.is_swagger2 else p.get("schema"))
    if shape.kind == "array":
        # 查询参数里的数组默认是 a=1&a=2；写明不展开的，以及路径与请求头里的，都是逗号连接
        exploded = p.get("collectionFormat") == "multi" if doc.is_swagger2 else p.get("explode") is not False
        if where != "query" or not exploded:
            return _Param(name, where, required, {"type": "string", "description": _describe(name, p, shape, "多个值用英文逗号隔开")})
    return _typed(doc, name, where, required, shape, p)


def _typed(doc: ApiDoc, wire: str, location: str, required: bool, shape: Shape, source: dict | None = None) -> _Param:
    """标量直接对应；数组、对象、说不清类型的降级成 JSON 文本。"""
    source = source or {}
    if shape.kind in SCALAR_KINDS:
        prop: dict = {"type": shape.kind}
        enum = [clean_text(x) for x in shape.enum if isinstance(x, str) and clean_text(x)]
        if shape.kind == "string" and enum and len(enum) == len(shape.enum) <= ENUM_MAX:
            prop["enum"] = enum
            extra = ""
        else:
            values = [clean_text(x) for x in shape.enum if clean_text(x)][:ENUM_MAX]
            extra = f"可选值：{'、'.join(values)}" if values else ""
        return _Param(wire, location, required, {**prop, "description": _describe(wire, source, shape, extra)})
    hint = {"array": "请传 JSON 数组", "object": "请传 JSON 对象"}.get(shape.kind, "请传 JSON，文本要带双引号")
    prop = {"type": "string", "description": _describe(wire, source, shape, hint + _outline(doc, shape))}
    return _Param(wire, location, required, prop, degraded=True)


def _describe(wire: str, source: dict, shape: Shape, extra: str = "") -> str:
    """参数说明：文档原话，后面括号里补上格式、默认值与怎么传。只是把参数名重写一遍的不要（FastAPI 自动生成的标题就是）。"""
    hints = [x for x in (
        f"格式 {shape.format}" if shape.kind == "string" and shape.format else "",
        f"默认 {clean_text(shape.default)}" if clean_text(shape.default) else "",
        extra,
    ) if x]
    text = clean_text(source.get("description")) or shape.description
    if re.sub(r"[\s_-]", "", text).lower() == re.sub(r"[\s_-]", "", wire).lower():
        text = ""
    tail = "；".join(hints)
    if text and tail:
        tail = f"（{tail}）"
    tail = tail[:PARAM_DESCRIPTION_MAX]
    # 先截原话再接提示：提示是"怎么传才对"，不能被长说明挤掉
    return text[: PARAM_DESCRIPTION_MAX - len(tail)] + tail


def _outline(doc: ApiDoc, shape: Shape) -> str:
    """数组 / 对象里有什么，只展开一层：模型不知道字段名就只能瞎猜。"""
    prefix = "，字段："
    if shape.kind == "array":
        shape = doc.simplify(shape.items)
        if shape.kind != "object" or not shape.properties:
            return f"，元素是{KIND_LABEL[shape.kind]}"
        prefix = "，每个元素的字段："
    parts = []
    for name, raw in list(shape.properties.items())[:OUTLINE_FIELDS]:
        child = doc.simplify(raw)
        label = KIND_LABEL[child.kind] + (f" {child.description[:20]}" if child.description else "")
        parts.append(f"{clean_text(name)}（{label}{'，必填' if name in shape.required else ''}）")
    if not parts:
        return ""
    return prefix + "、".join(parts) + ("等" if len(shape.properties) > OUTLINE_FIELDS else "")


# ---------- 请求体 ----------

def _body_params(doc: ApiDoc, node: dict, others: list[_Param], notes: list[str]) -> list[_Param]:
    """请求体：对象且放得下时每个字段一个参数，否则整个请求体一个参数。"""
    found = _body_schema(doc, node)
    if found is None:
        return []
    schema, required, description = found
    shape = doc.simplify(schema)
    # 只读字段是对方返回时才有的，发过去会被拒或忽略
    writable = {k: s for k, s in ((k, doc.simplify(v)) for k, v in shape.properties.items()) if not s.read_only}
    if shape.kind == "object" and writable and len(others) + len(writable) <= MAX_PROPERTIES:
        return [_typed(doc, clean_text(k), "body", k in shape.required, s) for k, s in writable.items() if clean_text(k)]
    if writable:
        notes.append(f"请求体有 {len(writable)} 个字段，放不下，合成了一个 JSON 参数")
    whole = _typed(doc, "body", "whole_body", required, shape, {"description": description or "请求体"})
    return [whole]


def _body_schema(doc: ApiDoc, node: dict) -> tuple[Any, bool, str] | None:
    """返回（结构, 是否必填, 说明）；没有请求体返回 None，不是 JSON 抛 OpenApiError。"""
    if doc.is_swagger2:
        body = next((p for p in (doc.deref(x) for x in _list(node.get("parameters"))) if p.get("in") == "body"), None)
        return (body.get("schema"), body.get("required") is True, clean_text(body.get("description"))) if body else None
    body = doc.deref(node.get("requestBody"))
    content = _dict(body.get("content"))
    if not content:
        return None
    for media, value in content.items():
        kind = str(media).split(";")[0].strip().lower()
        if kind in ("application/json", "*/*", "application/*") or kind.endswith("+json"):
            return _dict(value).get("schema"), body.get("required") is True, clean_text(body.get("description"))
    raise OpenApiError(f"请求体是 {'、'.join(clean_text(m)[:80] for m in list(content)[:3])}，目前只支持 JSON")


# ---------- 汇总 ----------

def _fit(params: list[_Param], notes: list[str]) -> list[_Param]:
    """参数最多 20 个：先保必填，可选的放不下就不要并说明；必填都放不下的接口导入不了。"""
    if len(params) <= MAX_PROPERTIES:
        return params
    required = [p for p in params if p.required]
    if len(required) > MAX_PROPERTIES:
        raise OpenApiError(f"必填参数有 {len(required)} 个，超过 {MAX_PROPERTIES} 个上限")
    optional = [p for p in params if not p.required]
    kept = required + optional[: MAX_PROPERTIES - len(required)]
    notes.append(f"可选参数太多，没有导入：{'、'.join(p.wire for p in params if p not in kept)}")
    return [p for p in params if p in kept]


def _assemble(params: list[_Param]) -> tuple[dict, list[str]]:
    """定参数名并拼成工具的参数声明。改过名的记下对方接口里的原名，发送时换回去。"""
    properties: dict[str, dict] = {}
    degraded: list[str] = []
    required: list[str] = []
    for p in params:
        name = _param_name(p, properties)
        remote = {} if name == p.wire else {"remote_name": p.wire}
        properties[name] = {**p.prop, "location": p.location, **remote}
        if p.required:
            required.append(name)
        if p.degraded:
            degraded.append(name)
    declared = ToolParameters.model_validate({"properties": properties, "required": required})
    return declared.model_dump(exclude_none=True), degraded


def _param_name(p: _Param, taken: dict) -> str:
    """参数名清洗成模型能用的写法；与别的位置重名（路径与请求体都有 id）时前面加上位置。"""
    base = re.sub(r"[^A-Za-z0-9_]+", "_", p.wire).strip("_") or p.location
    if param_name_error(base):  # 数字开头，或撞上保留名
        base = f"{p.location}_{base}"
    if base in taken:
        base = f"{p.location}_{base}"
    n, candidate = 2, base
    while candidate in taken:
        candidate, n = f"{base}_{n}", n + 1
    return candidate


def host_of(url: str) -> str:
    """服务地址的主机名，用来填目标地址白名单。地址不能用时抛 OpenApiError。"""
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError as e:
        raise OpenApiError(f"服务地址 {url[:100]!r} 写得不对") from e
    if parts.scheme not in ("http", "https") or not host or "{" in host:
        raise OpenApiError("服务地址要写完整，以 http:// 或 https:// 开头")
    if parts.username or parts.password:
        raise OpenApiError("服务地址里不能带账号密码，请在鉴权里填")
    if parts.query or parts.fragment:
        raise OpenApiError("服务地址只写到路径为止，不要带 ? 或 # 后面的内容")
    return host
