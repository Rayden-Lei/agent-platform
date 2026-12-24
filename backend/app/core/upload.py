"""上传文件的公共处理：文件名清洗、上传流落临时文件。知识库文档与对话附件共用（docs/15 KB-03、CH-13）。"""
import os
import re
import tempfile
import unicodedata

from fastapi import UploadFile

from app.core.exceptions import BizError

FILENAME_MAX_CHARS = 200
_CHUNK_BYTES = 1024 * 1024


def safe_filename(filename: str | None) -> str:
    """上传的文件名只取最后一段（/ 与反斜杠都算分隔符），去掉控制字符，限长（保留扩展名）。
    2026-09-29 前原样入库并拼进处理时的本地路径，以 / 开头的名字能让文件写到临时目录之外（docs/15 2.3 第 14 条）。"""
    name = re.split(r"[\\/]", filename or "")[-1]
    name = "".join(ch for ch in name if unicodedata.category(ch) != "Cc").strip()
    if len(name) > FILENAME_MAX_CHARS:
        stem, dot, ext = name.rpartition(".")
        keep_ext = dot and 0 < len(ext) <= 10
        name = stem[: FILENAME_MAX_CHARS - len(ext) - 1] + "." + ext if keep_ext else name[:FILENAME_MAX_CHARS]
    return name or "unnamed"


def extension_of(name: str) -> str:
    """文件名的小写扩展名（不带点），没有扩展名返回空串。"""
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def spool_upload(file: UploadFile, limit: int, *, prefix: str, too_large: BizError) -> str:
    """把上传流分块落到临时文件，返回路径；超过 limit 字节抛 too_large（413）并删掉半成品。阻塞 IO，在线程池里调用。

    为什么落盘而不是进内存：知识库上限 200MB，一次上传在内存里会同时存在多份副本；
    而 MinIO 的 fput_object 本来就是按块读文件，落盘反而少一次拷贝。
    分块读 + 边读边计数：file.size 拿不到时（分块传输）也拦得住，不会先整块读进内存再判断。

    调用方负责删除这个文件；这里用 delete=False 语义（mkstemp）是因为需要把路径跨函数传递。
    """
    fd, path = tempfile.mkstemp(prefix=prefix)
    written = 0
    try:
        with open(fd, "wb") as out:
            while chunk := file.file.read(_CHUNK_BYTES):
                written += len(chunk)
                if written > limit:
                    raise too_large
                out.write(chunk)
    except BaseException:
        # 任何失败（含 413）都要把半成品删掉，否则 200MB 的残留文件会堆满临时目录
        try:
            os.unlink(path)
        except OSError:
            pass  # 文件可能已经不在了；此时要往上抛的是原始异常，不能被清理失败盖住
        raise
    return path
