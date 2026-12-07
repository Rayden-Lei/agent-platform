"""知识库分段规则（docs/15 KB-05，FR-068）：可配置的分隔符、清洗、标题层级与表格处理。

为什么单独一个模块
------------------
分片规则此前硬编码在 pipeline.chunk_segments 与 parser.parse_table 里，用户看不到切出来长什么样，
切坏了只能删了重传。现在规则由前端提交（ChunkRules），**导入预览与该篇文档的实际处理走同一个函数**
（build_chunks），预览的总片数必须等于随后 process 得到的 chunk_total。

默认规则必须逐字节复现历史行为
------------------------------
默认值全部对齐改造前的硬编码：分隔符取 pipeline._CN_SEPARATORS 去掉末尾空串（代码自动补，保证任何
片段都切得下来）、标题切到 h3、表格首行作表头、首列作行标识、不清洗、Word 不合并段落。
否则存量文档的续处理会因为总数对不上而整篇重做（pipeline._resume_start 按总数判定能否续做）。

分层
----
本模块只依赖 rag 内部的 pipeline（解析入口与分片实现都在那里），不 import services（docs/06 第 1 节）。
"""
import re
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from app.rag import pipeline

# 默认分隔符：与历史行为一致。末尾的空串不放进模型（用户不传空串），由 splitter 在最末自动补，
# 保证任何片段都切得下来。
DEFAULT_SEPARATORS = [s for s in pipeline._CN_SEPARATORS if s]
MAX_SEPARATORS = 12
SEPARATOR_MAX_CHARS = 10
MAX_TABLE_SHEETS = 50
SHEET_NAME_MAX_CHARS = 100
KEY_COLUMN_MAX_CHARS = 100

Separator = Annotated[str, StringConstraints(min_length=1, max_length=SEPARATOR_MAX_CHARS)]
SheetName = Annotated[str, StringConstraints(min_length=1, max_length=SHEET_NAME_MAX_CHARS)]


class ChunkRules(BaseModel):
    """一篇文档的分段规则（严格模型：多余字段、越界值一律 422）。

    字段语义见计划共同契约：
    - 分隔符按优先级从高到低；代码自动在末尾补空串；
    - normalize_whitespace / remove_urls_emails 在分段之前清洗全文（含表格行）；
    - markdown_heading_levels：按 # 到这一级标题切；
    - docx_merge_short_paragraphs：同一标题下的相邻段落合并，合并后不超过 chunk_size；
    - table_header_row / table_sheets / table_key_column 只影响 csv / xlsx。
    """

    model_config = ConfigDict(extra="forbid")

    chunk_size: int = Field(500, ge=50, le=5000)
    chunk_overlap: int = Field(50, ge=0, le=1000)
    separators: list[Separator] = Field(default_factory=lambda: list(DEFAULT_SEPARATORS),
                                        min_length=1, max_length=MAX_SEPARATORS)
    normalize_whitespace: bool = False
    remove_urls_emails: bool = False
    markdown_heading_levels: int = Field(3, ge=1, le=6)
    docx_merge_short_paragraphs: bool = False
    table_header_row: int = Field(1, ge=1, le=50)
    table_sheets: list[SheetName] | None = Field(None, max_length=MAX_TABLE_SHEETS)
    table_key_column: str | None = Field(None, min_length=1, max_length=KEY_COLUMN_MAX_CHARS)

    @field_validator("separators")
    @classmethod
    def _unique_separators(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("分隔符不能重复")
        return value

    @model_validator(mode="after")
    def _overlap_below_size(self):
        if self.chunk_overlap >= self.chunk_size:
            raise ValueError("chunk_overlap 必须小于 chunk_size")
        return self


def default_chunk_rules(chunk_size: int, chunk_overlap: int) -> ChunkRules:
    """按知识库自己的 chunk_size / chunk_overlap 算默认规则（知识库详情接口与老文档处理都用它）。

    NULL 快照的老文档：处理时按知识库**当前**的 chunk_size / chunk_overlap + 其余默认值，即改造前的现状。
    """
    return ChunkRules(chunk_size=chunk_size or 500, chunk_overlap=chunk_overlap or 50)


def rules_for_document(doc, kb) -> ChunkRules:
    """文档处理时用哪套规则：有快照就用快照（续处理 / 重新解析都读它），没有就按知识库当前参数取默认规则。

    快照只在 process 接口写入；老上传方式与 process 之前的存量文档 chunk_rules 为 NULL，
    行为与改造前完全一致。快照值不合法（理论上不会发生）时让 ChunkRules 抛出来，文档落 failed，
    不去静默兜底成默认规则 —— 那会把用户配的规则悄悄换掉。
    """
    snapshot = getattr(doc, "chunk_rules", None)
    if snapshot:
        return ChunkRules.model_validate(snapshot)
    return default_chunk_rules(kb.chunk_size, kb.chunk_overlap)


# 清洗用的正则：网址 / 邮箱；连续空格（含制表符与全角空格）；3 个及以上换行
_URL_RE = re.compile(r"https?://[^\s\u3000]+")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_SPACE_RUN_RE = re.compile(r"[ \t\u3000]+")
_NEWLINE_RUN_RE = re.compile(r"\n{3,}")
_TRAILING_SPACE_RE = re.compile(r"[ \t\u3000]+(?=\n)")


def clean_text(text: str, rules: ChunkRules) -> str:
    """按规则清洗一段文本（分段之前，作用于所有片段，含表格行）。

    normalize_whitespace：连续空格 / 制表符 / 全角空格合并成一个半角空格；连续 3 个及以上换行
    合并成 2 个；去掉行尾空白。**不动单个与两个换行** —— 段落结构与 Markdown 标题都靠换行识别。
    remove_urls_emails：删掉 http(s):// 网址与邮箱地址。
    """
    if rules.remove_urls_emails:
        text = _EMAIL_RE.sub("", _URL_RE.sub("", text))
    if rules.normalize_whitespace:
        # 统一换行符后再按行去行尾空白：CRLF 的行尾是 \r，不先统一会残留
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        text = _SPACE_RUN_RE.sub(" ", text)
        text = _TRAILING_SPACE_RE.sub("", text)
        text = _NEWLINE_RUN_RE.sub("\n\n", text)
    return text


def _merge_docx_segments(segments: list, chunk_size: int) -> list:
    """Word 相邻段落在同一标题下合并（合并后不超过 chunk_size），不跨标题、不合并表格行。

    合并片的 meta 取第一段的：标题上下文、style 都以它为准；表格行（style == "Table"）独占一片，
    合并进去会让行号 / part 等表格语义错位。
    """
    merged: list = []
    current: dict | None = None
    for seg in segments:
        meta = seg.get("meta") or {}
        if current is None:
            current = {"content": seg["content"], "meta": dict(meta)}
            continue
        current_meta = current["meta"]
        same_heading = current_meta.get("heading") == meta.get("heading")
        both_prose = current_meta.get("style") != "Table" and meta.get("style") != "Table"
        if same_heading and both_prose and len(current["content"]) + 1 + len(seg["content"]) <= chunk_size:
            current["content"] += "\n" + seg["content"]
            continue
        merged.append(current)
        current = {"content": seg["content"], "meta": dict(meta)}
    if current is not None:
        merged.append(current)
    return merged


def build_chunks(local_path: str, file_type: str, rules: ChunkRules, warnings: list | None = None,
                 on_parsed=None) -> list:
    """解析 + 清洗 + 分段（**预览与文档处理唯一的入口**）：返回 [{"content", "meta"}]。

    warnings 传入列表时收集可读提示（行标识列不在表头、工作表名不存在等），预览接口直接返回给前端；
    文档处理不收集（写日志即可）。on_parsed 在解析完成、分段之前调用，供处理流水线把状态推到 "chunking"。
    解析入口取 pipeline.parse_document（而非直接 parser.parse_document）：既有用例与处理流水线都把它当作
    唯一的解析打桩点，不能因为多了一层就绕开它。
    """
    segments = pipeline.parse_document(local_path, file_type, rules=rules, warnings=warnings)
    if on_parsed is not None:
        on_parsed()
    segments = [{"content": clean_text(seg["content"], rules), "meta": seg["meta"]} for seg in segments]
    ext = (file_type or "").lower().lstrip(".")
    if ext == "docx" and rules.docx_merge_short_paragraphs:
        segments = _merge_docx_segments(segments, rules.chunk_size)
    return pipeline.chunk_segments(segments, file_type, rules.chunk_size, rules.chunk_overlap, rules=rules)


def available_sheets(local_path: str, file_type: str) -> list[str] | None:
    """xlsx 的工作表名清单（预览页让用户勾选）；其他类型返回 None。

    与解析同样用 read_only 模式，只读表名不读单元格。
    """
    ext = (file_type or "").lower().lstrip(".")
    if ext != "xlsx":
        return None
    import openpyxl

    wb = openpyxl.load_workbook(local_path, read_only=True, data_only=True)
    return [ws.title for ws in wb.worksheets]
