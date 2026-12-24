"""内置工具目录：平台自带哪些工具、给模型看的说明、参数声明与实现，全部只在这一处（docs/15 AG-08，FR-055）。

2026-12-25 前散在三处（这里只有参数、说明在 langchain_tools、实现在 executor 的分发表），新增一个要改三个文件；
时间与计算器还不在工具表里，每个智能体无条件挂上，工具页停用不掉。现在十个一视同仁：
登记成 tools 表的一行（type=builtin，name 必须是这里的键），按智能体的 tool_ids 绑定，停用即不暴露。

声明只存在于代码、不落库——落库迟早和代码实际接受的不一致；tool_service 对外序列化时一并返回，
于是三种工具类型共用同一套"按声明生成表单"的路径。声明格式与 tools/schema.ToolParameters 一致
（JSON Schema 子集：只支持标量、无嵌套）。
"""
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from app.tools import general


def _params(properties: dict | None = None, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": properties or {}, "required": required or []}


@dataclass(frozen=True)
class BuiltinTool:
    """一个内置工具。run 的参数名与 parameters 一一对应；带 * 的仅关键字参数由执行器注入（见 executor._call_builtin）。"""

    description: str  # 给模型看的：写清"什么时候用它"比写清"它做什么"更能减少误调用
    run: Callable[..., Any]
    parameters: dict = field(default_factory=_params)  # 默认"没有参数"：声明成空对象，前端据此显示"不需要参数"而不是 JSON 框
    is_async: bool = False
    external: bool = False  # 会访问平台以外的网络：分享访客默认不给用（与 HTTP / MCP 工具同一口径）


# 键是工具行的 name，执行时按它找实现
BUILTIN_TOOLS: dict[str, BuiltinTool] = {
    "current_time": BuiltinTool("获取当前日期和时间。", general.current_time),
    "calculator": BuiltinTool(
        "计算数学表达式，仅支持数字与 + - * / ** 运算。参数 expression 为算式字符串，如 \"(2+3)*4\"。",
        general.calculator,
        _params({"expression": {"type": "string", "description": "算式，支持数字与 + - * / ** ，如 (2+3)*4"}}, ["expression"]),
    ),
    "text_stats": BuiltinTool(
        "统计一段文本的字符数、词数与行数。需要知道长度、字数或行数时用。",
        general.text_stats,
        _params({"text": {"type": "string", "description": "要统计的文本"}}, ["text"]),
    ),
    "random_int": BuiltinTool(
        "生成指定区间内的随机整数。抽奖、随机编号、模拟数据时用。",
        general.random_int,
        _params({
            "min_value": {"type": "integer", "description": "下界（含），默认 1"},
            "max_value": {"type": "integer", "description": "上界（含），默认 100"},
        }),
    ),
    "random_choice": BuiltinTool(
        "从若干候选项里随机挑一个。候选项用换行或英文逗号分隔。",
        general.random_choice,
        _params({"items": {"type": "string", "description": "候选项，用换行或英文逗号分隔"}}, ["items"]),
    ),
    "base64_encode": BuiltinTool(
        "把文本编码成 base64 字符串。",
        general.base64_encode,
        _params({"text": {"type": "string", "description": "要编码的文本"}}, ["text"]),
    ),
    "base64_decode": BuiltinTool(
        "把 base64 字符串解码回文本。",
        general.base64_decode,
        _params({"encoded": {"type": "string", "description": "要解码的 base64 文本"}}, ["encoded"]),
    ),
    "json_query": BuiltinTool(
        "按点路径从 JSON 文档里取值，如 data.items[0].name。处理接口返回、配置文件等 JSON 时用。",
        general.json_query,
        _params({
            "json_text": {"type": "string", "description": "JSON 文档字符串"},
            "path": {"type": "string", "description": "点路径，如 data.items[0].name；留空取整个文档"},
        }, ["json_text"]),
    ),
    "http_request": BuiltinTool(
        "发起一次 HTTP 请求（GET/POST/PUT/DELETE/PATCH/HEAD）并返回状态码与响应体。需要访问外部接口时用；不能访问内网地址。",
        general.http_request,
        _params({
            "url": {"type": "string", "description": "完整地址，仅支持 http / https"},
            "method": {"type": "string", "description": "GET / POST / PUT / DELETE / PATCH / HEAD，默认 GET"},
            "headers": {"type": "string", "description": "请求头的 JSON 对象字符串，可空"},
            "body": {"type": "string", "description": "请求体原文，可空"},
        }, ["url"]),
        is_async=True, external=True,
    ),
    "web_search": BuiltinTool(
        "联网搜索网页，返回标题、链接、站点、日期与摘要片段。需要查实时信息、新闻或不确定的事实时用。",
        general.web_search,
        _params({
            "query": {"type": "string", "description": "搜索关键词"},
            "limit": {"type": "integer", "description": "返回条数，1-10，默认 5"},
        }, ["query"]),
        external=True,
    ),
}


def is_external(tool) -> bool:
    """这个工具行会不会访问平台以外的网络：HTTP 与 MCP 都会，内置工具看目录里的标记（不在目录里的按会，宁可多拦）。"""
    spec = BUILTIN_TOOLS.get(tool.name) if tool.type == "builtin" else None
    return spec is None or spec.external
