"""工具参数声明（FR-030）：`tools.config.parameters` 的 JSON Schema 子集。

三件事：声明本身的校验（ToolParameters）、按声明生成 pydantic 参数模型（build_args_model）、
调用前校验并规范化参数（validate_args / check_tool_args）。智能体对话、测试接口、工作流 tool 节点共用同一套规则。
"""
import json
import logging
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, create_model, field_validator, model_validator

from app.db.models import Tool

logger = logging.getLogger(__name__)

PROPERTY_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
MAX_PROPERTIES = 20
# 给模型用的参数名里不能出现的几个：前三个是 LangChain 调工具时自己的参数，模型传的同名值会被悄悄丢掉
# （self 直接报 TypeError）；model_config 是 pydantic 模型的配置项。2026-12-25 用 langchain-core 1.6.0 实测
RESERVED_PARAM_NAMES = frozenset({"config", "run_manager", "self", "model_config"})
_PY_TYPES = {"string": str, "number": float, "integer": int, "boolean": bool}


def param_name_error(name: str) -> str | None:
    """参数名能不能给模型用；能用返回 None，不能用返回原因。"""
    if not PROPERTY_NAME_RE.match(name):
        return f"参数名 {name!r} 不合法，应匹配 ^[A-Za-z_][A-Za-z0-9_]*$"
    if name.startswith("_"):
        return f"参数名 {name!r} 不能以下划线开头"
    if name in RESERVED_PARAM_NAMES:
        return f"参数名 {name!r} 是保留名，模型传的值会丢失，请换一个名字"
    return None


class ToolProperty(BaseModel):
    """单个参数：只支持四种标量类型；enum 只对 string 有意义。

    location / remote_name 只对 HTTP 工具有意义（docs/15 RS-07）：值放到请求的哪个位置、对方接口里叫什么
    （请求头常有连字符，做不了参数名）。不写 location 走原来的规则：GET 放查询参数，其他方法放请求体。
    whole_body 表示这个参数的值就是整个请求体，用于请求体是数组、或字段多到放不下的接口。
    """

    model_config = ConfigDict(extra="forbid")

    type: Literal["string", "number", "integer", "boolean"]
    description: str = ""
    enum: list[str] | None = None
    location: Literal["path", "query", "header", "body", "whole_body"] | None = None
    remote_name: str | None = Field(None, min_length=1, max_length=128)

    @model_validator(mode="after")
    def _enum_only_for_string(self) -> "ToolProperty":
        if self.enum is not None:
            if self.type != "string":
                raise ValueError("enum 只支持 string 类型的参数")
            if not self.enum:
                raise ValueError("enum 不能是空列表")
        return self


class ToolParameters(BaseModel):
    """参数声明整体：固定 object，不支持嵌套对象与数组。"""

    model_config = ConfigDict(extra="forbid")

    type: Literal["object"] = "object"
    properties: dict[str, ToolProperty] = Field(default_factory=dict)
    required: list[str] = Field(default_factory=list)

    @field_validator("properties")
    @classmethod
    def _check_property_names(cls, value: dict[str, ToolProperty]) -> dict[str, ToolProperty]:
        if len(value) > MAX_PROPERTIES:
            raise ValueError(f"参数最多 {MAX_PROPERTIES} 个，当前 {len(value)} 个")
        for name in value:
            if reason := param_name_error(name):
                raise ValueError(reason)
        whole = [name for name, p in value.items() if p.location == "whole_body"]
        if len(whole) > 1 or (whole and any(p.location == "body" for p in value.values())):
            raise ValueError(f"参数 {whole[0]!r} 已经是整个请求体，不能再有别的请求体参数")
        return value

    @model_validator(mode="after")
    def _required_must_be_declared(self) -> "ToolParameters":
        unknown = [name for name in self.required if name not in self.properties]
        if unknown:
            raise ValueError(f"required 引用了未声明的参数：{', '.join(unknown)}")
        optional_path = [n for n, p in self.properties.items() if p.location == "path" and n not in self.required]
        if optional_path:
            raise ValueError(f"路径参数必须是必填：{', '.join(optional_path)}")
        return self


def format_validation_error(exc: ValidationError) -> str:
    """把 pydantic 的错误列表压成一行"位置: 原因"，给 422 / 400 的 detail 与回给模型的工具结果用。"""
    parts = []
    for err in exc.errors():
        loc = ".".join(str(x) for x in err["loc"])
        parts.append(f"{loc}: {err['msg']}" if loc else err["msg"])
    return "; ".join(parts)


def parse_parameters(config: dict | None) -> ToolParameters:
    """从 tools.config 取参数声明；未声明视为无参数工具。声明不合法抛 ValidationError。"""
    raw = (config or {}).get("parameters")
    return ToolParameters() if raw is None else ToolParameters.model_validate(raw)


def build_args_model(parameters: ToolParameters, model_name: str = "ToolArgs") -> type[BaseModel]:
    """按声明生成参数模型：必填无默认值，可选默认 None，enum 转 Literal，未声明的键一律拒绝。"""
    fields: dict[str, Any] = {}
    for name, prop in parameters.properties.items():
        py_type: Any = Literal[tuple(prop.enum)] if prop.enum else _PY_TYPES[prop.type]
        if name in parameters.required:
            fields[name] = (py_type, Field(..., description=prop.description))
        else:
            fields[name] = (py_type | None, Field(None, description=prop.description))
    return create_model(model_name, __config__=ConfigDict(extra="forbid"), **fields)


def validate_args(parameters: ToolParameters, args: dict | None) -> tuple[dict, str]:
    """校验并规范化参数（"3" → 3 这类宽松转换保留）。返回 (参数, 错误文本)，错误文本为空即通过。"""
    try:
        parsed = build_args_model(parameters).model_validate(args or {})
    except ValidationError as e:
        return {}, format_validation_error(e)
    return parsed.model_dump(exclude_none=True), ""


def check_tool_args(tool: Tool, args: dict | None) -> dict:
    """调用外部工具前按其声明校验参数，不合法抛 ValueError("参数校验失败：...")；内置工具原样放行（它们有原生签名）。

    mcp 与 http 同样按声明校验：MCP 工具的 parameters 是同步时从远端 inputSchema 转来的，
    结构就是本模块的 ToolParameters 子集（docs/17 §5.3 第 1 条）。
    """
    if tool.type not in ("http", "mcp"):
        return args or {}
    normalized, error = validate_args(parse_parameters(tool.config), args)
    if error:
        raise ValueError(f"参数校验失败：{error}")
    return normalized


def restore_degraded(tool: Tool, args: dict) -> dict:
    """把降级成字符串的参数（config.degraded_params 点名的那些）按 JSON 解析回对象 / 数组。HTTP 与 MCP 工具共用。

    参数声明只有标量，嵌套结构只能让模型传 JSON 文本；对方要的却是真数组 / 真对象，发送前必须还原。
    解析失败保留原样并记日志：对方可能本来就要一个普通字符串，让对方去判错。
    """
    degraded = [n for n in ((tool.config or {}).get("degraded_params") or []) if n in args]
    if not degraded:
        return args
    out = dict(args)
    for name in degraded:
        value = out[name]
        if not isinstance(value, str):
            continue
        try:
            out[name] = json.loads(value)
        except (json.JSONDecodeError, RecursionError):  # 文本是模型写的，嵌套几万层也得接住
            logger.info("工具 %s 的参数 %s 不是合法 JSON，按原样转发", tool.name, name)
    return out
