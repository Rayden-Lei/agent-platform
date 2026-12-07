import csv
import io
import logging
import subprocess

logger = logging.getLogger(__name__)


def parse_document(file_path: str, file_type: str, rules=None, warnings: list | None = None) -> list:
    """按文件类型解析，返回 [{content, meta}] 片段列表。

    rules 是可选的分段规则（app.rag.chunk_rules.ChunkRules）：表格类型据此决定表头行、工作表与行标识列；
    其他类型不受影响（标题层级 / 清洗 / 合并都在分片阶段做）。rules 为 None 时行为与改造前一致。
    warnings 传入列表时收集可读提示（工作表名不存在、行标识列不在表头）。
    """
    ext = (file_type or "").lower().lstrip(".")
    if ext in ("txt",):
        return parse_text(file_path)
    if ext in ("md", "markdown"):
        return parse_markdown(file_path)
    if ext == "pdf":
        return parse_pdf(file_path)
    if ext == "docx":
        return parse_docx(file_path)
    if ext in ("csv", "xlsx"):  # .xls 是老格式，openpyxl 读不了；上传时已拒绝（kb_service.check_upload）
        return parse_table(file_path, ext, rules=rules, warnings=warnings)
    if ext in ("png", "jpg", "jpeg", "webp", "bmp"):
        return parse_image(file_path)
    raise ValueError(f"不支持的文件类型: {file_type}")


def _read_text(file_path: str) -> str:
    """先按 UTF-8（兼容 BOM）解码，失败再按 GBK/GB18030（顺序不能反：gb18030 几乎能解任何字节）。

    Windows 上导出的 txt/csv 常见 GBK 编码，直接按 utf-8 读会抛 UnicodeDecodeError。
    """
    with open(file_path, "rb") as f:
        raw = f.read()
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        # 不是 UTF-8：按 GBK/GB18030 再试一次，仍失败才报错（原始异常挂在 __cause__ 上便于排查）
        try:
            return raw.decode("gb18030")
        except UnicodeDecodeError as e:
            raise ValueError("文件编码无法识别：只支持 UTF-8 与 GBK/GB18030") from e


def parse_text(file_path: str) -> list:
    """纯文本：整篇作为一个片段返回，meta 标记 type=text。"""
    return [{"content": _read_text(file_path), "meta": {"type": "text"}}]


def parse_markdown(file_path: str) -> list:
    """Markdown：整篇作为一个片段返回（分片阶段再按标题切分），meta 标记 type=markdown。"""
    return [{"content": _read_text(file_path), "meta": {"type": "markdown"}}]


def parse_pdf(file_path: str) -> list:
    """PDF：按页提取文本，每页一个片段并记录 page（1 起）；空白页跳过。"""
    from pypdf import PdfReader

    reader = PdfReader(file_path)
    result = []
    for i, page in enumerate(reader.pages):
        text = page.extract_text() or ""
        if text.strip():
            result.append({"content": text, "meta": {"type": "pdf", "page": i + 1}})
    return result or [{"content": "", "meta": {"type": "pdf"}}]


def parse_docx(file_path: str) -> list:
    """Word(docx)：按正文顺序遍历段落与表格，记录所在 heading（最近的标题文本）与 style。

    python-docx 的 Document.paragraphs 只给段落，正文里的表格会整块丢失；iter_inner_content()
    按文档顺序返回 Paragraph / Table，表格才能落在它原本的位置。表格按行拆片段（首行作表头），
    每行一个 "表头1: 值 | 表头2: 值" 片段，供分片阶段保留标题上下文。
    嵌套表格不递归：内核文字随外层单元格的 .text 带出。
    """
    import docx
    from docx.text.paragraph import Paragraph

    d = docx.Document(file_path)
    result = []
    current_heading = ""
    table_no = 0
    for item in d.iter_inner_content():
        if isinstance(item, Paragraph):
            text = item.text.strip()
            if not text:
                continue
            style = (item.style.name if item.style else "") or ""
            if style.startswith("Heading") or style == "Title":
                current_heading = text
            result.append({"content": text, "meta": {"type": "docx", "heading": current_heading, "style": style}})
        else:
            table_no += 1
            result.extend(_docx_table_segments(item, table_no, current_heading))
    return result or [{"content": "", "meta": {"type": "docx"}}]


def _cell_text(cell) -> str:
    """单元格文字压成一行：多段落/换行在 " | " 拼接的片段里会破坏可读性。"""
    return " ".join((cell.text or "").split())


def _unique_cells(row) -> list:
    """合并单元格在 python-docx 里会在相邻位置重复同一个 cell，按底层 _tc 去重后再拼。"""
    seen = set()
    cells = []
    for cell in row.cells:
        key = id(cell._tc)
        if key in seen:
            continue
        seen.add(key)
        cells.append(cell)
    return cells


def _docx_table_segments(table, table_no: int, heading: str) -> list:
    """表格按行拆片段：≥2 行时首行作表头，其余每行一片；只有 1 行时直接 " | " 连接各单元格。"""
    texts = [[_cell_text(c) for c in _unique_cells(row)] for row in table.rows]
    if not texts:
        return []

    def _meta(row_no: int) -> dict:
        return {"type": "docx", "heading": heading, "style": "Table", "table": table_no, "row": row_no}

    if len(texts) == 1:
        content = " | ".join(t for t in texts[0] if t)
        return [{"content": content, "meta": _meta(1)}] if content else []

    header = texts[0]
    result = []
    for row_no, row in enumerate(texts[1:], start=2):
        parts = []
        for i in range(min(len(header), len(row))):
            val = row[i]
            if val:
                parts.append(f"{header[i]}: {val}")
        if parts:
            result.append({"content": " | ".join(parts), "meta": _meta(row_no)})
    return result


def parse_table(file_path: str, ext: str, rules=None, warnings: list | None = None) -> list:
    """表格(csv/xlsx)：表头行作列名，每行拼成 "列名: 值 | ..." 片段并记录真实行号 row。

    csv 用 _read_text 读取（UTF-8 / GBK 都认，带 BOM 也行）；xlsx 用 read_only 模式降低内存占用，
    并遍历全部工作表（只读 wb.active 会把其余表的行整块丢掉），每片 meta 记 sheet。

    rules（可选）支持三件事：table_header_row 指定第几行是表头（之前的行跳过，meta.row 仍是文件里的真实行号）、
    table_sheets 只解析这些工作表（不存在的表名逐个进 warnings）、table_key_column 校验是否在表头里
    （找不到就往 warnings 记一条"已按首列处理"；挪到行首是分片阶段的事）。
    """
    header_row = getattr(rules, "table_header_row", 1) or 1
    wanted_sheets = getattr(rules, "table_sheets", None)
    key_column = getattr(rules, "table_key_column", None)
    if ext == "csv":
        rows = [row for row in csv.reader(io.StringIO(_read_text(file_path), newline=""))]
        if key_column and not _header_has(rows, header_row, key_column):
            _warn_once(warnings, f"行标识列「{key_column}」不在表头中，已按首列处理")
        result = _table_row_segments(rows, header_row=header_row)
    else:
        import openpyxl

        wb = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
        if not wb.worksheets:  # 工作簿里一张表都没有（删光了或文件损坏），读下去没有可解析内容
            raise ValueError("Excel 没有可读的工作表")
        if wanted_sheets:
            titles = [ws.title for ws in wb.worksheets]
            for name in wanted_sheets:
                if name not in titles:
                    _warn_once(warnings, f"工作表「{name}」不在工作簿中，已跳过")
            selected = [ws for ws in wb.worksheets if ws.title in set(wanted_sheets)]
            if not selected:
                raise ValueError("选中的工作表都不存在")
        else:
            selected = wb.worksheets
        result = []
        for ws in selected:
            rows = [[("" if c.value is None else str(c.value)) for c in row] for row in ws.iter_rows()]
            if not any(val.strip() for row in rows for val in row):
                continue  # 整张表没有非空单元格（空 sheet）：跳过，不产生占位片段
            if key_column and not _header_has(rows, header_row, key_column):
                _warn_once(warnings, f"行标识列「{key_column}」不在表头中，已按首列处理")
            result.extend(_table_row_segments(rows, sheet=ws.title, header_row=header_row))

    return result or [{"content": "", "meta": {"type": "table"}}]


def _header_has(rows: list, header_row: int, key_column: str) -> bool:
    """行标识列是否在表头里（按单元格去空白比较）：不在时由分片阶段退回首列。"""
    if len(rows) < header_row:
        return True  # 连表头都没有：没有可校验的表头，不重复报"列不在表头"
    return key_column in {(cell or "").strip() for cell in rows[header_row - 1]}


def _warn_once(warnings: list | None, message: str) -> None:
    """同一条提示只记一次（多工作表的表格里行标识列缺失会在每张表上重复命中）。"""
    if warnings is not None and message not in warnings:
        warnings.append(message)


def _table_row_segments(rows: list, sheet: str | None = None, header_row: int = 1) -> list:
    """header_row 行作表头，其余每行一个 "列名: 值 | ..." 片段；整行都空的行跳过。

    meta.row 是文件里的真实行号（表头前的行跳过但计数照旧），页面上"第几行"才对得上原文件。
    """
    if not rows or len(rows) < header_row:
        return []
    header = rows[header_row - 1]
    extra = {"sheet": sheet} if sheet is not None else {}
    result = []
    for idx, row in enumerate(rows[header_row:], start=header_row + 1):
        parts = []
        for i in range(min(len(header), len(row))):
            val = (row[i] or "").strip()
            if val:
                parts.append(f"{header[i]}: {val}")
        if parts:
            result.append({"content": " | ".join(parts), "meta": {"type": "table", "row": idx, **extra}})
    return result


def parse_image(file_path: str) -> list:
    """图片：调用 tesseract OCR（chi_sim+eng）识别文字。

    tesseract 未安装、执行异常或识别失败都不会让文档处理失败：
    返回空文本片段，由流水线标记文档为"无有效切片"并记 WARN 日志。
    """
    try:
        r = subprocess.run(
            ["tesseract", file_path, "stdout", "-l", "chi_sim+eng", "--psm", "6"],
            capture_output=True, text=True, timeout=120,
        )
        text = (r.stdout or "").strip()
        if r.returncode != 0:
            # tesseract 装了但识别失败（语言包缺失、图片损坏）：返回空文本，文档会被标记为无切片
            logger.warning("OCR 识别失败 file=%s returncode=%s stderr=%s", file_path, r.returncode, (r.stderr or "")[:200])
    except FileNotFoundError:
        logger.warning("未安装 tesseract，图片 %s 无法 OCR，按空文本处理", file_path)
        text = ""
    except (subprocess.SubprocessError, OSError) as e:
        logger.warning("OCR 执行异常 file=%s error=%s", file_path, e)
        text = ""
    return [{"content": text, "meta": {"type": "image"}}]
