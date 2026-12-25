"""接口文档（OpenAPI 3.x / Swagger 2.0）的读取与结构化简（docs/15 RS-07）。

只做两件事：把文本安全地读成字典（ApiDoc.load），把任意 JSON Schema 化简成"是什么类型、有哪些字段"（ApiDoc.simplify）。
怎么变成工具在 openapi_import.py。

文档是外部输入，三种撑爆服务器的写法都要挡住：
- 极深的嵌套：用纯 Python 的加载器，超深只会 RecursionError；C 版加载器会段错误、整个后端进程没了（2026-12-25 实测）
- YAML 合并写法 `<<`：几行就能展开成几十亿个键。OpenAPI 规范本来就只允许 JSON 能表达的写法，直接不收
- $ref / allOf 互相引用：按步数封顶，超了就放弃这一个接口
外部文件与网址的 $ref 一律不读：读了就等于让平台替人访问任意地址。
"""
import json
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import unquote

import yaml

MAX_CONTENT_BYTES = 1024 * 1024
# 处理一个接口最多展开多少层结构；正常接口几十步，只有互相套娃的文档会到这个数
MAX_STEPS = 5000
MAX_DEPTH = 30
SCALAR_KINDS = ("string", "number", "integer", "boolean")


class OpenApiError(ValueError):
    """文档读不了或某个接口处理不了。message 直接给使用者看。"""


class _Loader(yaml.SafeLoader):
    """安全加载器，另外拒绝合并写法 `<<`（原因见模块说明）。"""

    def flatten_mapping(self, node):
        if any(key.tag == "tag:yaml.org,2002:merge" for key, _ in node.value):
            raise OpenApiError(f"第 {node.start_mark.line + 1} 行用了 YAML 的合并写法（<<），请先展开再导入")


def clean_text(value: Any) -> str:
    """文档里的说明文字：YAML 会把 1.0、2024 这类读成数字；\\x00 写不进 PostgreSQL，残缺的 \\ud83d 编不成 UTF-8。"""
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return ""
    return str(value).replace("\x00", "").encode("utf-8", "ignore").decode("utf-8").strip()


@dataclass
class Shape:
    """化简后的结构。kind 为 any 表示说不清（多选一、没写类型），按任意 JSON 处理。"""

    kind: str = "any"
    description: str = ""
    enum: list[Any] = field(default_factory=list)
    default: Any = None
    format: str = ""
    read_only: bool = False
    properties: dict[str, Any] = field(default_factory=dict)
    required: set[str] = field(default_factory=set)
    items: Any = None


class ApiDoc:
    def __init__(self, data: dict):
        self.data = data
        self.steps = 0

    @classmethod
    def load(cls, text: str) -> "ApiDoc":
        """读成字典并确认是接口文档。JSON 先试（快，而且报错更准），不是 JSON 再按 YAML 读。"""
        size = len(text.encode("utf-8"))
        if size > MAX_CONTENT_BYTES:
            raise OpenApiError(f"文档 {size / 1024 / 1024:.1f} MB，超过 1 MB 上限，请只保留要用的接口再导入")
        try:
            data = json.loads(text) if text.lstrip().startswith("{") else yaml.load(text, Loader=_Loader)
        except json.JSONDecodeError as e:
            raise OpenApiError(f"JSON 格式不对：第 {e.lineno} 行第 {e.colno} 列附近") from e
        except yaml.YAMLError as e:
            mark = getattr(e, "problem_mark", None)
            raise OpenApiError("YAML 格式不对" + (f"：第 {mark.line + 1} 行附近" if mark else "")) from e
        except RecursionError as e:
            raise OpenApiError("文档嵌套太深，读不了") from e
        except OpenApiError:
            raise
        except ValueError as e:  # 不存在的日期、几千位的数字，加载器抛的是普通 ValueError
            raise OpenApiError(f"文档里有读不了的值：{str(e)[:100]}") from e
        if not isinstance(data, dict):
            raise OpenApiError("内容不是接口文档：需要 OpenAPI 3.x 或 Swagger 2.0 的 JSON / YAML")
        if not clean_text(data.get("openapi")).startswith("3.") and clean_text(data.get("swagger")) != "2.0":
            raise OpenApiError("没有找到 openapi: 3.x 或 swagger: \"2.0\" 版本声明，确认这是接口文档而不是普通配置")
        if not isinstance(data.get("paths"), dict) or not data["paths"]:
            raise OpenApiError("文档里没有任何接口（paths 是空的）")
        return cls(data)

    @property
    def is_swagger2(self) -> bool:
        return "swagger" in self.data

    def deref(self, node: Any) -> dict:
        """顺着 $ref 找到真正的定义，只认文档内的引用。引用处自己写的字段（说明等）盖在定义上面。"""
        overlay: dict = {}
        while isinstance(node, dict) and "$ref" in node:
            self.steps += 1
            if self.steps > MAX_STEPS:
                raise OpenApiError("结构互相引用、展开不完")
            ref = node["$ref"]
            if not isinstance(ref, str) or not ref.startswith("#/"):
                raise OpenApiError(f"引用了文档之外的内容 {str(ref)[:100]!r}，请先合并成一份文档")
            overlay = {**{k: v for k, v in node.items() if k != "$ref"}, **overlay}
            target: Any = self.data
            for part in ref[2:].split("/"):
                key = unquote(part).replace("~1", "/").replace("~0", "~")
                target = target.get(key) if isinstance(target, dict) else None
            if target is None:
                raise OpenApiError(f"引用的 {ref[:100]!r} 在文档里找不到")
            node = target
        return {**node, **overlay} if isinstance(node, dict) else {}

    def simplify(self, schema: Any, depth: int = 0) -> Shape:
        """化简一层结构；字段的值保持原样，调用方要看哪个再化简哪个。depth 是 allOf / anyOf 套了几层。"""
        self.steps += 1
        if self.steps > MAX_STEPS or depth > MAX_DEPTH:
            raise OpenApiError("结构互相引用、展开不完")
        node = self.deref(schema)
        shape = Shape(
            description=clean_text(node.get("description")) or clean_text(node.get("title")),
            default=node.get("default"), format=clean_text(node.get("format")), read_only=node.get("readOnly") is True,
        )
        if isinstance(node.get("properties"), dict):
            shape.properties = {str(k): v for k, v in node["properties"].items()}
        if isinstance(node.get("required"), list):
            shape.required = {str(x) for x in node["required"]}
        if isinstance(node.get("enum"), list):
            shape.enum = [x for x in node["enum"] if x is not None]
        shape.items = node.get("items")
        shape.kind = self._own_kind(node, shape)
        for part in node["allOf"] if isinstance(node.get("allOf"), list) else []:
            self._absorb(shape, self.simplify(part, depth + 1))
        self._absorb_choice(shape, node.get("anyOf") or node.get("oneOf"), depth)
        return shape

    @staticmethod
    def _own_kind(node: dict, shape: Shape) -> str:
        kinds = node.get("type")
        # OpenAPI 3.1 用 ["string", "null"] 表示可为空
        names = [k for k in (kinds if isinstance(kinds, list) else [kinds]) if isinstance(k, str) and k != "null"]
        if len(names) == 1:
            return names[0] if names[0] in (*SCALAR_KINDS, "object", "array") else "any"
        if names:
            return "string" if all(n in SCALAR_KINDS for n in names) else "any"
        if shape.properties:
            return "object"
        if shape.items is not None:
            return "array"
        return "string" if shape.enum and all(isinstance(x, str) for x in shape.enum) else "any"

    @staticmethod
    def _absorb(shape: Shape, other: Shape) -> None:
        """把 allOf 里的一份并进来：字段与必填取并集，其余谁先有算谁的。"""
        shape.properties = {**other.properties, **shape.properties}
        shape.required |= other.required
        if shape.kind == "any":
            shape.kind = other.kind
        shape.description = shape.description or other.description
        shape.enum = shape.enum or other.enum
        shape.format = shape.format or other.format
        shape.default = other.default if shape.default is None else shape.default
        shape.items = other.items if shape.items is None else shape.items
        shape.read_only = shape.read_only or other.read_only

    def _absorb_choice(self, shape: Shape, options: Any, depth: int) -> None:
        """多选一：去掉"可为空"后只剩一种就当它是那一种（FastAPI 的可选字段都这么写）；都是标量时按文本收。"""
        if not isinstance(options, list) or not options or shape.kind != "any":
            return
        parts = [self.simplify(o, depth + 1) for o in options if not (isinstance(o, dict) and o.get("type") == "null")]
        if len(parts) == 1:
            self._absorb(shape, parts[0])
        elif parts and all(p.kind in SCALAR_KINDS for p in parts):
            shape.kind = parts[0].kind if len({p.kind for p in parts}) == 1 else "string"
