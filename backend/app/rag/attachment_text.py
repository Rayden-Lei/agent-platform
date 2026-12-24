"""对话附件 → 纯文本（docs/15 CH-13）：校验文件的真实类型，读出文字，读够上限就停。

与知识库解析（rag/parser）的分工：知识库要切片、要检索，一行一段并重复列名；附件是整份塞给模型看的，
要的是"同样的字数里装下更多内容"，所以表格按行直出、不重复表头，读够 max_chars 就不再往下读。

PDF 在本机读文字层，不走知识库用的 MinerU：附件是使用者自己的文件，不该为了问一句话就发给第三方服务；
而且要当场读完返回，等不了在线解析的几分钟。代价是扫描件没有文字层，读不了，会明确提示。
"""
import csv
import io
import logging
import time
import unicodedata
import zipfile
from collections.abc import Iterator

from app.core.exceptions import BizError
from app.rag.parser import parse_document, read_text

logger = logging.getLogger(__name__)

# 能读的类型。图片理解是另一条（CH-17，要模型支持视觉），不在这里用 OCR 凑
ATTACHMENT_EXTENSIONS = ("txt", "md", "markdown", "csv", "docx", "xlsx", "pdf")
_TEXT_EXTENSIONS = ("txt", "md", "markdown", "csv")
# docx / xlsx 是 zip 包：看包里有没有对应的主体目录，才能区分"改了扩展名的别的 zip"
_OFFICE_PART = {"docx": "word/", "xlsx": "xl/"}
_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # 老版 .doc / .xls，以及加了密码的 docx / xlsx
_HEAD_BYTES = 8192

# 解压后的总大小上限：10MB 的 zip 能解出几十 GB（压缩炸弹），机器只有 1.7GB 内存，必须在解析前拦下
_MAX_UNZIPPED_BYTES = 100 * 1024 * 1024
# 单个文件最多读这么久：上百页的 PDF 逐页读文字层很慢，到点就用已经读到的部分，按"内容过长"处理
_MAX_SECONDS = 20

# PDF 字体缺 ToUnicode 时，中文会被提取成长得一样的康熙部首字符（"⽤户"≠"用户"），逐字换回常用字。
# 不能对全文做 NFKC：那会把中文全角标点也换成半角。简体部首（⻓、⻔…）Unicode 没给兼容映射，
# "⼾"给的是繁体"戶"，这些单独列出
_RADICALS = {code: unicodedata.normalize("NFKC", chr(code)) for code in range(0x2F00, 0x2FD6)}
_RADICALS.update({ord(radical): char for radical, char in zip("⼾⻅⻆⻉⻋⻓⻔⻙⻚⻛⻜⻢⻥⻦⻨⻩⻬⻮⻰⻳", "户见角贝车长门韦页风飞马鱼鸟麦黄齐齿龙龟", strict=True)})


def extract_text(path: str, ext: str, max_chars: int) -> tuple[str, bool]:
    """读出文件的文字，返回 (文本, 是否因过长截断)。

    内容与扩展名不符、有密码、读不出任何文字都是 400，文案直接给使用者看；
    解析库自己抛的异常（文件损坏）也归为 400：是文件的问题，不是服务故障。
    """
    _check_content(path, ext)
    try:
        text, truncated = _collect(_pieces(path, ext), max_chars)
    except BizError:
        raise
    except Exception as e:
        # 解析库对损坏文件抛的异常五花八门（KeyError、zlib.error、PdfReadError…），逐个列举不现实；
        # 异常类型进日志，文件内容不进
        logger.warning("附件解析失败 ext=%s error=%s: %s", ext, type(e).__name__, str(e)[:200])
        raise BizError(400, "文件读不出来，可能已经损坏；请重新导出一份再上传") from e
    if not text:
        hint = "（扫描件或纯图片的 PDF 没有文字，读不了）" if ext == "pdf" else ""
        raise BizError(400, f"文件里没有可读取的文字{hint}")
    return text, truncated


def _check_content(path: str, ext: str) -> None:
    """按文件头校验真实类型，不信扩展名与 Content-Type（两者都由客户端给）。"""
    with open(path, "rb") as f:
        head = f.read(_HEAD_BYTES)
    if not head:
        raise BizError(400, "文件是空的")
    if ext == "pdf":
        if b"%PDF-" not in head[:1024]:  # 规范允许文件头前有少量杂字节
            raise BizError(400, "这不是有效的 PDF 文件")
        return
    if ext in _TEXT_EXTENSIONS:
        if b"\x00" in head:
            raise BizError(400, "这不是文本文件，请确认扩展名与内容一致")
        return
    if head.startswith(_OLE_MAGIC):
        raise BizError(400, f"文件有密码保护，或是老版 Office 格式；请去掉密码并另存为 .{ext} 后上传")
    try:
        with zipfile.ZipFile(path) as z:
            entries = z.infolist()
    except zipfile.BadZipFile as e:
        raise BizError(400, f"这不是有效的 .{ext} 文件") from e
    if not any(entry.filename.startswith(_OFFICE_PART[ext]) for entry in entries):
        raise BizError(400, f"这不是有效的 .{ext} 文件")
    if sum(entry.file_size for entry in entries) > _MAX_UNZIPPED_BYTES:
        raise BizError(400, "文件解压后太大，请拆分后再上传")


def _pieces(path: str, ext: str) -> Iterator[str]:
    """按类型逐段给出文字；是生成器，读够了就不再往下解析。"""
    if ext == "pdf":
        return _pdf_pages(path)
    if ext == "xlsx":
        return _xlsx_rows(path)
    if ext == "csv":
        return _csv_rows(path)
    return (segment["content"] for segment in parse_document(path, ext))


def _collect(pieces: Iterator[str], max_chars: int) -> tuple[str, bool]:
    """逐段拼接，到字数或时间上限就停。NUL 字符要去掉：PostgreSQL 的 text 列存不了。"""
    deadline = time.monotonic() + _MAX_SECONDS
    parts: list[str] = []
    total = 0
    for piece in pieces:
        cleaned = piece.replace("\x00", "").strip()
        if cleaned:
            parts.append(cleaned)
            total += len(cleaned) + 1  # 加 1 是段与段之间的换行
        if total > max_chars or time.monotonic() > deadline:
            # 到时间上限时后面还有没有内容并不知道，按"没读全"处理：宁可多提示一句，不能让人以为读完了
            return "\n".join(parts)[:max_chars].strip(), True
    return "\n".join(parts), False


def _pdf_pages(path: str) -> Iterator[str]:
    from pypdf import PasswordType, PdfReader

    reader = PdfReader(path)
    # 很多 PDF 只限制编辑、打开不需要密码，空密码能解开；解不开才是真的要密码
    if reader.is_encrypted and reader.decrypt("") == PasswordType.NOT_DECRYPTED:
        raise BizError(400, "PDF 有密码保护，请去掉密码后上传")
    for number, page in enumerate(reader.pages, start=1):
        text = page.extract_text().translate(_RADICALS).strip()
        if text:
            yield f"【第 {number} 页】\n{text}"


def _xlsx_rows(path: str) -> Iterator[str]:
    import openpyxl

    # 传文件对象而不是路径：openpyxl 对路径会先查扩展名，而临时文件名没有扩展名
    with open(path, "rb") as f:
        book = openpyxl.load_workbook(f, read_only=True, data_only=True)
        for sheet in book.worksheets:
            named = False
            for row in sheet.iter_rows(values_only=True):
                line = _row_line(["" if value is None else str(value) for value in row])
                if not line:
                    continue
                if not named:  # 空工作表不出标题
                    yield f"【工作表：{sheet.title}】"
                    named = True
                yield line


def _csv_rows(path: str) -> Iterator[str]:
    return (_row_line(row) for row in csv.reader(io.StringIO(read_text(path), newline="")))


def _row_line(cells: list[str]) -> str:
    """一行表格 → " | " 分隔的一行文字；单元格里的换行压成空格，末尾的空单元格去掉，整行为空返回空串。"""
    cleaned = [" ".join(cell.split()) for cell in cells]
    while cleaned and not cleaned[-1]:
        cleaned.pop()
    return " | ".join(cleaned)
