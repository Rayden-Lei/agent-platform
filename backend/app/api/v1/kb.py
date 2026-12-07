"""知识库（KB）路由：知识库 CRUD、访问权限、文档上传 / 解析 / 重新解析 / 分块查看、批量操作、库内检索。

仅 admin / developer 角色访问；每个接口再按知识库的可见性过滤（docs/15 KB-01）：
知识库对当前角色不可见时一律 404「知识库不存在」，列表里也看不到。文档解析在后台任务中异步执行。
"""

import threading
from datetime import datetime, timezone
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Query, UploadFile
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.orm import Session

from app.config import settings
from app.core.batch import BATCH_MAX_IDS, BatchIn, run_batch
from app.core.deps import require_roles
from app.core.exceptions import BizError
from app.core.pagination import PageParams, SortParams, id_list_param, page_params, sort_params, time_range
from app.db.models import User
from app.db.session import get_db
from app.rag.chunk_rules import ChunkRules
from app.rag.pipeline import schedule_processing
from app.services import chunk_service, kb_service

router = APIRouter(prefix="/knowledge-bases", tags=["kb"])

DocStatus = Literal["pending", "uploading", "parsing", "chunking", "ready", "failed"]
KbRole = Literal["admin", "developer", "caller"]

# 导入预览的并发闸门（docs/15 KB-05）：最多同时 2 个，满了直接 429，不排队占请求线程
_preview_slots = threading.BoundedSemaphore(kb_service.PREVIEW_SLOTS)


class KnowledgeBaseUpdateIn(BaseModel):
    """更新知识库的请求体：名称、描述、文档分块参数。取值范围 2026-09-29 起校验（422，docs/15 KB-03）。
    2026-10-05 起权限改走 PUT /{kb_id}/access、向量模型建库后不可改：带 is_public / visible_roles / embedding_model 一律 422，
    不悄悄忽略 —— 此前整体覆盖时，只想改名称的保存会把别人刚改的权限盖回去（docs/15 KB-01）。"""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=128)
    description: str = Field("", max_length=2000)
    chunk_size: int = Field(500, ge=50, le=5000)
    chunk_overlap: int = Field(50, ge=0, le=1000)

    @model_validator(mode="after")
    def _overlap_below_size(self):
        if self.chunk_overlap >= self.chunk_size:
            raise ValueError("chunk_overlap 必须小于 chunk_size")
        return self


class KnowledgeBaseIn(KnowledgeBaseUpdateIn):
    """创建知识库的请求体：在更新字段之外，embedding_model_id 绑定向向量模型，is_public / visible_roles 是初始访问权限。

    2026-11-08 起 embedding_model 自由字符串改成外键 embedding_model_id（一次切换，不留兼容层）：
    此前那个字段只落库不生效，默认值还写成了本平台不存在的 text-embedding-3-small，
    建完库看到的名字和实际用的模型是两回事。现在建库必须选一个真实存在且启用的模型，
    入库与检索都按它走；建库后不可改（换了向量空间，已有切片就废了）。
    """

    model_config = ConfigDict(extra="forbid")
    embedding_model_id: int = Field(ge=1, description="绑定的向量模型 ID，取值见 GET /embedding-models/options")
    is_public: bool = True
    visible_roles: list[KbRole] = []


class KbAccessIn(BaseModel):
    """访问权限：is_public 为真时所有角色可见；否则只有 visible_roles 内的角色可见（admin 始终可见）。"""

    is_public: bool
    visible_roles: list[KbRole] = []


class SearchIn(BaseModel):
    """知识库检索请求体：query 检索词（1～1000 字），top_k 返回条数（1～50），debug 返回检索调试信息。"""

    query: str = Field(min_length=1, max_length=1000)
    top_k: int = Field(4, ge=1, le=50)
    debug: bool = False


class KbBatchIn(BatchIn[Literal["delete"]]):
    """action 只接受 delete，其余值 422。"""


class DocumentBatchIn(BatchIn[Literal["delete", "reprocess"]]):
    """action 只接受 delete / reprocess，其余值 422。"""


class DocumentUpdateIn(BaseModel):
    """文档启停（docs/15 KB-04）：只接受 is_enabled，缺了 422（不给默认值，避免空请求被当成"启用"）。"""

    model_config = ConfigDict(extra="forbid")
    is_enabled: bool


class ChunkCreateIn(BaseModel):
    """人工新增切片：正文去首尾空白后 1～8000 字，空或超长 422。"""

    model_config = ConfigDict(extra="forbid")
    content: str = Field(min_length=1, max_length=chunk_service.CHUNK_CONTENT_MAX)


class ChunkUpdateIn(BaseModel):
    """编辑切片：content 与 is_enabled 至少给一个（都没给 422）；content 变化才重算向量。"""

    model_config = ConfigDict(extra="forbid")
    content: str | None = Field(None, min_length=1, max_length=chunk_service.CHUNK_CONTENT_MAX)
    is_enabled: bool | None = None

    @model_validator(mode="after")
    def _at_least_one(self):
        if self.content is None and self.is_enabled is None:
            raise ValueError("至少提供 content 或 is_enabled 之一")
        return self


class ChunkBatchIn(BatchIn[Literal["enable", "disable", "delete"]]):
    """切片批量：action 只接受 enable / disable / delete，其余值 422。"""


class PreviewIn(BaseModel):
    """导入预览请求体：一条分段规则（ChunkRules 严格模型，字段越界 / 多余字段 422）。"""

    model_config = ConfigDict(extra="forbid")
    chunk_rules: ChunkRules


class ProcessIn(BaseModel):
    """按规则处理待处理文档：doc_ids 上限与去重沿用 BatchIn 口径，每篇带同一份规则快照。"""

    model_config = ConfigDict(extra="forbid")
    doc_ids: list[int] = Field(min_length=1, max_length=BATCH_MAX_IDS)
    chunk_rules: ChunkRules

    def unique_ids(self) -> list[int]:
        """去重且保序（与 BatchIn.unique_ids 同一口径）。"""
        seen: set[int] = set()
        return [doc_id for doc_id in self.doc_ids if not (doc_id in seen or seen.add(doc_id))]


@router.get("")
def list_kbs(
    params: PageParams = Depends(page_params),
    sort: SortParams = Depends(sort_params),
    q: str | None = Query(None, max_length=64, description="名称模糊匹配"),
    is_public: bool | None = Query(None),
    ids: list[int] | None = Depends(id_list_param),
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("admin", "developer")),
):
    """知识库列表（分页），支持名称模糊、公开 / 受限、主键清单（ids）过滤；sort 可选 id / name / updated_at；附文档与切片统计。
    ids 同样只在当前角色可见的库里取，看不到的库按不存在处理（不出现在结果里，不报错）。"""
    return kb_service.list_kbs(db, user, params, q, is_public, sort, ids=ids)


@router.post("")
def create_kb(data: KnowledgeBaseIn, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """新建知识库。"""
    return kb_service.create_kb(db, data, user)


# 固定路径必须声明在 /{kb_id} 之前
@router.post("/batch")
def batch_kbs(data: KbBatchIn, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """批量删除知识库：逐条独立执行并返回成功与失败清单。"""
    return run_batch(db, data.unique_ids(), lambda kb_id: kb_service.delete_kb(db, kb_id, user))


@router.get("/upload-policy")
def upload_policy(user: User = Depends(require_roles("admin", "developer"))):
    """上传策略：允许的扩展名与大小上限（MB）。前端据此设 accept 与上传前预检，不硬编码。"""
    return kb_service.upload_policy()


@router.get("/{kb_id}")
def get_kb(kb_id: int, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """知识库详情（含统计、绑定它的智能体、各身份能否检索）。"""
    return kb_service.get_kb_detail(db, kb_id, user)


@router.put("/{kb_id}")
def update_kb(kb_id: int, data: KnowledgeBaseUpdateIn, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """更新名称、描述与切片参数；权限走 PUT /{kb_id}/access。"""
    return kb_service.update_kb(db, kb_id, data, user)


@router.put("/{kb_id}/access")
def update_access(kb_id: int, data: KbAccessIn, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """改访问权限，立即生效、不用重新解析；非 admin 不能把自己排除在外（400）。返回与详情同形的知识库。"""
    return kb_service.update_access(db, kb_id, data, user)


@router.get("/{kb_id}/access-log")
def list_access_changes(kb_id: int, params: PageParams = Depends(page_params), db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """访问权限的变更记录（建库时的初始权限与每次修改，新的在前），分页。"""
    return kb_service.list_access_changes(db, kb_id, user, params)


@router.delete("/{kb_id}")
def delete_kb(kb_id: int, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """按 ID 删除知识库。"""
    kb_service.delete_kb(db, kb_id, user)
    return {"code": 0, "message": "ok"}


@router.post("/{kb_id}/documents")
async def upload_document(
    kb_id: int,
    file: UploadFile = File(...),
    auto_process: bool = Query(True, description="false 时只上传为待处理（pending），不排队，供导入向导先预览再处理"),
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("admin", "developer")),
):
    """上传文档（docs/04 4.8）：文件名只保留最后一段并清洗，扩展名须在上传策略的白名单内（400），
    超过 KB_UPLOAD_MAX_MB 413；这些都在写 MinIO、建文档行之前拒绝。

    2026-12-07 起支持两阶段导入（docs/15 KB-05）：auto_process=false 建成 pending、不排队，
    交给 POST /{kb_id}/documents/process 按规则处理；返回体形状不变。
    """
    name, ext = await run_in_threadpool(kb_service.check_upload, db, kb_id, user, file.filename, file.size)
    # 先把上传流落到临时文件，再流式传给 MinIO。
    # 之前是"整块读进内存 → bytes 传给 MinIO"：一次上传里同时存在请求体、bytearray、
    # bytes 拷贝与 put_object 的流四份数据，而 KB_UPLOAD_MAX_MB 是 200MB ——
    # 几个大文件并发就能把进程撑爆（机器只有 1.7GB 内存）。
    # 现在内存占用与文件大小无关，超大文件在落盘阶段就会被 413 拦下。
    tmp_path = await run_in_threadpool(_spool_upload, file, settings.KB_UPLOAD_MAX_MB * 1024 * 1024)
    # 存 MinIO 是阻塞 IO（几十 MB 的文件走公网要几十秒），必须挪出事件循环 ——
    # 写在 async 路由里会占住整个进程：2026-09-06 一次上传卡了 436 秒，期间所有接口都不响应，页面看着像服务挂了
    doc = await run_in_threadpool(kb_service.create_document_from_path, db, kb_id, user, name, ext, tmp_path,
                                  file.content_type or "application/octet-stream", pending=not auto_process)
    # 解析 / 分块 / 向量化放入后台任务异步执行，接口先返回文档记录，前端轮询 status；pending 不排队等 process
    if auto_process:
        schedule_processing(doc.id)
    return {"id": doc.id, "kb_id": kb_id, "name": name, "file_type": doc.file_type, "status": doc.status}


def _spool_upload(file: UploadFile, limit: int) -> str:
    """把上传流分块落到临时文件，返回路径。超过上限 413 并删掉半成品。

    为什么落盘而不是进内存：上限是 200MB，一次上传在内存里会同时存在多份副本；
    而 MinIO 的 fput_object 本来就是按块读文件，落盘反而少一次拷贝。
    分块读 + 边读边计数：file.size 拿不到时（分块传输）也拦得住，不会先整块读进内存再判断。

    调用方（`create_document_from_path`）负责删除这个文件；这里用 delete=False 是因为
    需要把路径跨函数传递，Windows 上打开中的临时文件也无法第二次打开。
    """
    import tempfile

    fd, path = tempfile.mkstemp(prefix="kb-upload-")
    written = 0
    try:
        with open(fd, "wb") as out:
            while True:
                chunk = file.file.read(1024 * 1024)
                if not chunk:
                    break
                written += len(chunk)
                if written > limit:
                    raise kb_service.upload_too_large()
                out.write(chunk)
    except BaseException:
        # 任何失败（含 413）都要把半成品删掉，否则 200MB 的残file 会堆满 /tmp
        import os
        try:
            os.unlink(path)
        except OSError:
            pass
        raise
    return path


@router.get("/{kb_id}/documents")
def list_documents(
    kb_id: int,
    params: PageParams = Depends(page_params),
    sort: SortParams = Depends(sort_params),
    status: DocStatus | None = Query(None),
    q: str | None = Query(None, max_length=128, description="文件名模糊匹配"),
    file_type: str | None = Query(None, max_length=16),
    created_from: datetime | None = Query(None),
    created_to: datetime | None = Query(None),
    needs_rebuild: bool | None = Query(None, description="为 true 时只列含需要重建切片的文档（降级入库 / 换过维度 / 换过模型）"),
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("admin", "developer")),
):
    """知识库下的文档列表（分页），可按状态、文件名、类型、上传时间区间、是否需要重建过滤；sort 可选 id / name / status / chunk_count / created_at。"""
    created_from, created_to = time_range(created_from, created_to)
    return kb_service.list_documents(db, kb_id, user, params, status, q, file_type, created_from, created_to, sort,
                                     needs_rebuild=needs_rebuild)


@router.get("/{kb_id}/documents/{doc_id}")
def get_document(kb_id: int, doc_id: int, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """单篇文档详情：与列表项同形（含 is_enabled、manual_chunk_count），给前端文档二级页用。
    知识库不可见 404「知识库不存在」，文档不属于该库 404「文档不存在」。"""
    return kb_service.get_document(db, kb_id, doc_id, user)


@router.post("/{kb_id}/documents/{doc_id}/preview")
def preview_document(kb_id: int, doc_id: int, data: PreviewIn, db: Session = Depends(get_db),
                     user: User = Depends(require_roles("admin", "developer"))):
    """按分段规则预览切出来的前 50 片（docs/15 KB-05）：任意状态的文档都能预览，不落库、不改文档、不写审计。

    解析整篇文件，进程内最多同时跑 kb_service.PREVIEW_SLOTS 个；满了直接 429（非阻塞取信号量，不排队）。
    解析失败 400 带可读原因；知识库不可见或文档不属于该库 404。
    """
    if not _preview_slots.acquire(blocking=False):
        raise BizError(429, "预览请求较多，请稍后再试")
    try:
        return kb_service.preview_document(db, kb_id, doc_id, data.chunk_rules, user)
    finally:
        _preview_slots.release()


@router.put("/{kb_id}/documents/{doc_id}")
def update_document(kb_id: int, doc_id: int, data: DocumentUpdateIn, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """文档启停（docs/15 KB-04）：停用后整篇不参与检索，切片与处理进度保留；写审计 enable / disable。"""
    return kb_service.set_document_enabled(db, kb_id, doc_id, data.is_enabled, user)


@router.get("/{kb_id}/documents/{doc_id}/download")
def download_document(kb_id: int, doc_id: int, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """下载原文件（docs/15 KB-04）：从 MinIO 流式返回，不整块读进内存；对象不存在 404「原文件不存在」。

    Content-Disposition 同时给 ASCII 兜底名与 RFC 5987 的 filename*（UTF-8 百分号编码），
    中文文件名在现代浏览器里不会乱码。Content-Type 按 file_type 给。下载写审计。
    """
    info = kb_service.document_download(db, kb_id, doc_id, user)
    ext = info["file_type"] or "bin"
    fallback = f"document-{doc_id}.{ext}"
    disposition = f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(info['name'], safe='')}"
    return StreamingResponse(info["stream"], media_type=info["media_type"],
                             headers={"Content-Disposition": disposition})


@router.get("/{kb_id}/rebuild-status")
def rebuild_status(kb_id: int, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """需要重建的切片：{kb_id, stale_documents, stale_chunks, by_reason: {degraded, other_dim, other_model}}。
    重建走文档批量的 reprocess；知识库不可见 404。"""
    return kb_service.get_rebuild_status(db, kb_id, user)


# 固定路径必须声明在 /{doc_id} 之前
@router.post("/{kb_id}/documents/batch")
def batch_documents(kb_id: int, data: DocumentBatchIn,  db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """批量删除 / 重新解析文档：逐条独立执行；重新解析的文档排进后台任务。知识库不可见时整个请求 404，不逐条报失败。"""
    kb_service.get_kb(db, kb_id, user.role)
    queued: list[int] = []

    def _apply(doc_id: int) -> None:
        doc = kb_service.apply_document_batch_action(db, kb_id, doc_id, data.action, user)
        if doc is not None:
            queued.append(doc.id)

    result = run_batch(db, data.unique_ids(), _apply)
    for doc_id in queued:
        schedule_processing(doc_id)
    return result


# 固定路径必须声明在 /{doc_id} 之前
@router.post("/{kb_id}/documents/process")
def process_documents(kb_id: int, data: ProcessIn, db: Session = Depends(get_db),
                      user: User = Depends(require_roles("admin", "developer"))):
    """按规则处理 pending 文档（docs/15 KB-05 两阶段导入）：逐条独立，返回 {succeeded, failed}。

    每篇用带前置条件的 UPDATE（pending → uploading）写状态与规则快照，影响 0 行就进 failed
    「文档不在待处理状态」—— 防连点重复排队，也不把已按别的规则处理过的文档重排一遍。
    提交之后才排队（schedule_processing），后台线程才能读到 uploading 与快照。
    知识库不可见整个请求 404，不逐条报失败（与批量删除 / 重新解析同口径）。
    """
    kb_service.get_kb(db, kb_id, user.role)
    queued: list[int] = []

    def _apply(doc_id: int) -> None:
        kb_service.prepare_process(db, kb_id, doc_id, data.chunk_rules, user)
        queued.append(doc_id)

    result = run_batch(db, data.unique_ids(), _apply)
    for doc_id in queued:
        schedule_processing(doc_id)
    return result


@router.post("/{kb_id}/documents/{doc_id}/resume")
def resume_document(kb_id: int, doc_id: int,  db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """中断后继续处理：失败或已无心跳的处理中文档，从已入库的切片接着向量化（切片参数没变时不重来）；正常处理中 400。"""
    doc = kb_service.prepare_resume(db, kb_id, doc_id, user)
    schedule_processing(doc.id, True)
    return {"id": doc.id, "status": doc.status, "chunk_count": doc.chunk_count, "chunk_total": doc.chunk_total}


@router.post("/{kb_id}/documents/{doc_id}/reprocess")
def reprocess_document(kb_id: int, doc_id: int,  db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """重新解析文档（失败的文档重试，或切片参数改了之后重建）：清掉旧切片后排进后台任务；处理中的文档 400。"""
    doc = kb_service.prepare_reprocess(db, kb_id, doc_id, user)
    schedule_processing(doc.id)
    return {"id": doc.id, "status": doc.status}


@router.get("/{kb_id}/documents/{doc_id}/chunks")
def list_chunks(
    kb_id: int,
    doc_id: int,
    params: PageParams = Depends(page_params),
    q: str | None = Query(None, max_length=200, description="正文包含匹配（按字面量，% _ \\ 不当通配符）"),
    is_enabled: bool | None = Query(None, description="按启停筛选"),
    source: Literal["parsed", "manual"] | None = Query(None, description="按来源筛选：解析产物 / 人工新增"),
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("admin", "developer")),
):
    """指定文档的分块列表（分页，按 id 升序）：可搜正文、按启停与来源筛选，用于查看与维护解析结果。"""
    return chunk_service.list_chunks(db, kb_id, doc_id, user, params, q, is_enabled, source)


@router.post("/{kb_id}/documents/{doc_id}/chunks")
def create_chunk(kb_id: int, doc_id: int, data: ChunkCreateIn, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """人工新增一条切片：同步向量化后写库（source=manual），返回新切片。
    文档处理中 400；内容空或超 8000 字 422；向量服务降级时响应 embedding_degraded=true。"""
    return chunk_service.create_chunk(db, kb_id, doc_id, data.content, user)


# 固定路径必须声明在 /{chunk_id} 之前
@router.post("/{kb_id}/documents/{doc_id}/chunks/batch")
def batch_chunks(kb_id: int, doc_id: int, data: ChunkBatchIn, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """批量启用 / 停用 / 删除切片：逐条独立执行并返回成功与失败清单（docs/15 KB-04）。"""
    return run_batch(db, data.unique_ids(),
                     lambda chunk_id: chunk_service.apply_batch_action(db, kb_id, doc_id, chunk_id, data.action, user))


@router.put("/{kb_id}/documents/{doc_id}/chunks/{chunk_id}")
def update_chunk(kb_id: int, doc_id: int, chunk_id: int, data: ChunkUpdateIn, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """编辑切片：content 变化才重算向量；is_enabled 只改启停。切片不属于该文档 404「切片不存在」。"""
    return chunk_service.update_chunk(db, kb_id, doc_id, chunk_id, data.content, data.is_enabled, user)


@router.delete("/{kb_id}/documents/{doc_id}/chunks/{chunk_id}")
def delete_chunk(kb_id: int, doc_id: int, chunk_id: int, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """删除一条切片；写审计 delete。"""
    chunk_service.delete_chunk(db, kb_id, doc_id, chunk_id, user)
    return {"code": 0, "message": "ok"}


@router.delete("/{kb_id}/documents/{doc_id}")
def delete_document(kb_id: int, doc_id: int, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """删除指定文档及其分块。"""
    kb_service.delete_document(db, kb_id, doc_id, user)
    return {"code": 0, "message": "ok"}


@router.post("/{kb_id}/search")
def search(kb_id: int, data: SearchIn, db: Session = Depends(get_db), user: User = Depends(require_roles("admin", "developer"))):
    """在知识库内检索（检索评测）：知识库不可见 404；按当前角色检索。"""
    return kb_service.search_kb(db, kb_id, user, data.query, data.top_k, debug=data.debug)


@router.get("/{kb_id}/export")
def export_kb(
    kb_id: int,
    format: Literal["csv", "jsonl"] = Query("csv", description="导出格式：csv 或 jsonl"),
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("admin", "developer")),
):
    """导出知识库的全部切片（docs/15 KB-16）：每个切片一行，按 (文档, 切片序号) 升序。

    format 只接受 csv / jsonl，其余值 422。csv 带 UTF-8 BOM（Excel 直接打开不乱码），
    jsonl 每行一个 JSON 对象（meta 是对象不是字符串）。
    知识库不可见 404；导出写一条 export 审计。
    流式输出：生成器自己开数据库会话，见 kb_service._export_rows。
    """
    stream = kb_service.export_kb(db, kb_id, user, format)
    # 文件名用 ASCII（库名可能是中文，放进 Content-Disposition 会被浏览器乱码）
    filename = f"kb-{kb_id}-{datetime.now(timezone.utc).strftime('%Y%m%d')}.{format}"
    media_type = "text/csv; charset=utf-8" if format == "csv" else "application/x-ndjson; charset=utf-8"
    return StreamingResponse(stream, media_type=media_type,
                             headers={"Content-Disposition": f'attachment; filename="{filename}"'})
