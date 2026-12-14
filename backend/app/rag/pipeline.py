"""文档入库流水线：下载 → 解析 → 分片 → 向量化 → 写切片（含权限标签与向量后端快照）。

单篇文档的完整处理链在 process_document 中串起，任一阶段失败统一落 doc.error 并置 failed。
"""
import logging
import os
import socket
import tempfile
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from langchain_text_splitters import MarkdownHeaderTextSplitter, RecursiveCharacterTextSplitter
from sqlalchemy import func

from app.config import settings
from app.db.models import Document, DocumentChunk, KnowledgeBase
from app.db.session import SessionLocal
from app.rag import embedding_dims
from app.rag.embeddings import EmbeddingResult, embed_texts_detailed
from app.rag.minio_client import download_file
from app.rag.parser import parse_document
from app.core import alerts
from app.services import embedding_model_service, settings_service

logger = logging.getLogger(__name__)

_CN_SEPARATORS = ["\n\n", "\n", "。", "！", "？", "；", "，", " ", ""]
# 表格行里字段之间的分隔（与 parser.parse_table 一致）
_FIELD_SEP = " | "
# 向量化 + 写库按批推进并逐批提交（几万行的表格不能攒到最后一次 commit）；批大小、并发请求数、写库缓冲
# 都是运行时参数（settings_service.ingest_options，页面"导入设置"），每篇文档开始处理时读一次
# 本节点标识：共享库上本机与服务器各跑一个后端，文档只由创建它的节点处理与续处理
NODE_NAME = socket.gethostname()[:128]
# 文档处理的并发闸门：多篇同时上传时按 INGEST_CONCURRENCY 排队处理（默认串行），等待中的文档状态仍是 uploading
_ingest_slots: threading.Semaphore | None = None
_ingest_slots_lock = threading.Lock()
# 排队等待期间刷心跳的间隔（秒）：实际取它与 INGEST_STALL_SECONDS/3 的较小值，保证排队中的文档不会被判成"中断"
QUEUE_HEARTBEAT_SECONDS = 60


def _ingest_slot() -> threading.Semaphore:
    global _ingest_slots
    with _ingest_slots_lock:
        if _ingest_slots is None:
            _ingest_slots = threading.Semaphore(max(1, settings.INGEST_CONCURRENCY))
        return _ingest_slots


def _text_splitter(chunk_size: int, chunk_overlap: int, separators: list | None = None) -> RecursiveCharacterTextSplitter:
    """通用递归分片器：分隔符按中文习惯配置（段落/句/逗号优先级，见 _CN_SEPARATORS）。

    separators 由调用方给时用它（用户配置的分段规则），否则用默认。is_separator_regex 保持默认 False：
    用户填的 "." "*" 是字面量分隔符，不能被当成正则。末尾的空串保证任何片段都切得下来。
    """
    return RecursiveCharacterTextSplitter(chunk_size=chunk_size, chunk_overlap=chunk_overlap,
                                          separators=separators or _CN_SEPARATORS, is_separator_regex=False)


def chunk_segments(segments: list, file_type: str, chunk_size: int, chunk_overlap: int, rules=None) -> list:
    """按文件类型对解析片段做差异化分片。

    rules（可选 ChunkRules）带来可配置的标题层级、分隔符与表格行标识列；None 时与改造前逐字节一致。
    文档处理与预览都经 chunk_rules.build_chunks 调用它，不另写一份。
    """
    ext = (file_type or "").lower().lstrip(".")
    separators = [*rules.separators, ""] if rules is not None else _CN_SEPARATORS
    heading_levels = getattr(rules, "markdown_heading_levels", 3) or 3
    chunks = []

    if ext in ("md", "markdown"):
        # Markdown：按标题层级分片，保留标题
        splitter = MarkdownHeaderTextSplitter(
            headers_to_split_on=[("#" * level, f"h{level}") for level in range(1, heading_levels + 1)],
            strip_headers=False,
        )
        for seg in segments:
            try:
                for mc in splitter.split_text(seg["content"]):
                    meta = {**seg["meta"], "headings": mc.metadata}
                    if len(mc.page_content) <= chunk_size:
                        chunks.append({"content": mc.page_content, "meta": meta})
                        continue
                    # 单个标题小节超过 chunk_size（如一个 6000 字的长节）：再用与纯文本相同的长度切分，
                    # 否则整节会变成一个远超 chunk_size 的切片，检索命中后塞爆上下文。
                    for sc in _text_splitter(chunk_size, chunk_overlap, separators).split_text(mc.page_content):
                        chunks.append({"content": sc, "meta": meta})
            except Exception as e:
                # 标题结构异常（如代码块里的 # 导致解析失败）时退回通用切片，不影响整篇入库
                logger.warning("Markdown 按标题分片失败，退回通用切片：%s", e)
                for sc in _text_splitter(chunk_size, chunk_overlap, separators).split_text(seg["content"]):
                    chunks.append({"content": sc, "meta": seg["meta"]})
    elif ext == "pdf":
        # PDF：按页再按段落切片，保留页码
        splitter = _text_splitter(chunk_size, chunk_overlap, separators)
        for seg in segments:
            for sc in splitter.split_text(seg["content"]):
                chunks.append({"content": sc, "meta": seg["meta"]})
    elif ext == "docx":
        # Word：按段落切片，保留标题上下文
        splitter = _text_splitter(chunk_size, chunk_overlap, separators)
        for seg in segments:
            for sc in splitter.split_text(seg["content"]):
                chunks.append({"content": sc, "meta": seg["meta"]})
    elif ext in ("csv", "xlsx", "xls"):
        # 表格：按行分片（每行一个语义单元，保留列名）；超长行按字段边界再切，每片带上行标识列（默认首列）
        for seg in segments:
            if rules is None:
                chunks.extend(split_table_row(seg, chunk_size, chunk_overlap))
            else:
                chunks.extend(split_table_row(seg, chunk_size, chunk_overlap,
                                              key_column=rules.table_key_column, separators=separators))
    elif ext in ("png", "jpg", "jpeg", "webp", "bmp"):
        # 图片：OCR 文字按段落切片
        splitter = _text_splitter(chunk_size, chunk_overlap, separators)
        for seg in segments:
            for sc in splitter.split_text(seg["content"]):
                chunks.append({"content": sc, "meta": seg["meta"]})
    else:
        # 纯文本：通用段落切片
        splitter = _text_splitter(chunk_size, chunk_overlap, separators)
        for seg in segments:
            for sc in splitter.split_text(seg["content"]):
                chunks.append({"content": sc, "meta": seg["meta"]})

    return [c for c in chunks if c["content"].strip()]


def split_table_row(seg: dict, chunk_size: int, chunk_overlap: int, key_column: str | None = None,
                    separators: list | None = None) -> list:
    """表格行超过 chunk_size 时按字段边界切成多片，每片都以行标识列（如"标题: 紫杉醇注射液"）开头，保证独立可读；
    单个字段就超长的（如说明书里的"注意事项"）再用通用分片器切，续片标 "字段名(续)"。meta 保留行号并加 part 序号。

    key_column 是行标识列的表头名（ChunkRules.table_key_column）：不为空时把该列挪到最前、每片都以它开头；
    None 或行里没有这一列时沿用首列（改造前的行为）。
    """
    content = seg["content"]
    if key_column:
        content = _move_key_field_first(content, key_column)
    if len(content) <= chunk_size:
        return [{"content": content, "meta": seg["meta"]}]
    parts = content.split(_FIELD_SEP)
    key = parts[0]
    pieces: list = []
    group: list = []

    def flush():
        # 只剩行标识自己的组不单独成片（每片都会带上它）
        if group and group != [key]:
            body = _FIELD_SEP.join(group)
            pieces.append(body if body.startswith(key) else key + _FIELD_SEP + body)
        group.clear()

    budget = max(chunk_size - len(key) - len(_FIELD_SEP), chunk_size // 2)
    for part in parts:
        if len(part) > budget:
            flush()
            label, _, value = part.partition(": ")
            if not value:
                label, value = "内容", part
            for i, sub in enumerate(_text_splitter(budget - len(label) - 6, chunk_overlap, separators).split_text(value)):
                pieces.append(f"{key}{_FIELD_SEP}{label}{'(续)' if i else ''}: {sub}")
            continue
        if group and len(_FIELD_SEP.join(group + [part])) > budget:
            flush()
        group.append(part)
    flush()
    if not pieces:
        return [{"content": content, "meta": seg["meta"]}]
    return [{"content": piece, "meta": {**seg["meta"], "part": n}} for n, piece in enumerate(pieces, start=1)]


def _move_key_field_first(content: str, key_column: str) -> str:
    """把 "列名: 值" 形式的行标识字段挪到最前（行里没有这一列时原样返回）。"""
    parts = content.split(_FIELD_SEP)
    prefix = key_column + ":"
    for i, part in enumerate(parts):
        if part.startswith(prefix):
            if i:
                parts.insert(0, parts.pop(i))
            return _FIELD_SEP.join(parts)
    return content


def _empty_parse_error(file_type: str) -> str:
    """解析 + 分片后一片都没有时的可读原因：用户看到的不能只是"就绪却检索不到"。"""
    ext = (file_type or "").lower().lstrip(".")
    if ext == "pdf":
        return "未提取到文本：可能是扫描版 PDF（没有文字层），请先 OCR 后再上传"
    if ext in ("png", "jpg", "jpeg", "webp", "bmp"):
        return "未识别出文字：OCR 没有结果（服务器可能未安装 tesseract，或图片中没有文字）"
    return "未提取到文本：文件内容为空"


# 文档处理的后台执行器（2026-11-08）。
#
# 为什么不能用 BackgroundTasks：它是**同步函数**，Starlette 会把它丢进 anyio 的默认线程池
# （40 线程），而同一批线程也正是 FastAPI 里所有 `def` 路由的运行时。process_document 里
# 还有 `while not slot.acquire(timeout=...)` 这种**阻塞等待**：几篇大文件并发上传就能把池占满，
# 表现是整站变慢（所有同步路由一起排队），而不是"只有文档处理慢"。
#
# 改成自己的守护线程：与请求线程池彻底隔离，排队等待只占自己的线程。
_worker_lock = threading.Lock()
_worker: "ThreadPoolExecutor | None" = None


def _executor() -> "ThreadPoolExecutor":
    """文档处理专用线程池（进程内单例）。

    上限取 INGEST_CONCURRENCY + 4：真正干活的最多是 INGEST_CONCURRENCY 个（下面还有信号量守着），
    额外几个用来容纳"排队等信号量"的任务，不至于让第 N+1 篇一直不进线程（那样连心跳都不刷）。
    """
    global _worker
    if _worker is None:
        with _worker_lock:
            if _worker is None:
                _worker = ThreadPoolExecutor(
                    max_workers=max(2, settings.INGEST_CONCURRENCY + 4),
                    thread_name_prefix="ingest",
                )
    return _worker


def schedule_processing(doc_id: int, resume: bool = False) -> None:
    """把一篇文档丢给**文档处理专用**线程池（不占请求线程池）。

    语义与原来的 background_tasks.add_task 一致：立即返回、不阻塞请求；
    异常在 worker 里自行消化（process_document 内部已经把失败落到 doc.error）。
    """
    _executor().submit(process_document, doc_id, resume)


def process_document(doc_id: int, resume: bool = False) -> None:
    """后台处理一篇文档：下载 → 解析 → 分片 → 向量化 → 入库。失败落 doc.error 并记日志。多篇排队时按 INGEST_CONCURRENCY 串行。

    resume=True 表示续处理：切片是确定性的，重新解析分片后若总数与上次一致，就从已入库的第 N 片接着向量化；
    总数不一致（切片参数改了）则清掉重来。
    """
    slot = _ingest_slot()
    if not slot.acquire(blocking=False):
        logger.info("文档 %s 排队等待处理（前面还有文档在向量化）", doc_id)
        # 等待期间定期刷心跳：排在一篇一小时的文档后面本来就要等很久，不刷会被前端和 prepare_resume 判成"中断"，
        # 用户点"继续处理"就会给同一篇再排一个任务，前一个做完后后一个发现切片已齐全反而清掉重做
        interval = min(QUEUE_HEARTBEAT_SECONDS, max(1, settings.INGEST_STALL_SECONDS / 3))
        _touch_heartbeat(doc_id)
        while not slot.acquire(timeout=interval):
            _touch_heartbeat(doc_id)
    try:
        _process_document(doc_id, resume)
    finally:
        slot.release()


def _touch_heartbeat(doc_id: int) -> None:
    """只刷新处理中文档的 heartbeat_at。刷不上不影响处理本身，记 WARN 后下一轮再试。"""
    db = SessionLocal()
    try:
        db.query(Document).filter(Document.id == doc_id, Document.status.in_(("uploading", "parsing", "chunking"))).update(
            {Document.heartbeat_at: datetime.now(timezone.utc)}, synchronize_session=False)
        db.commit()
    except Exception as e:
        db.rollback()
        logger.warning("文档 %s 排队心跳刷新失败：%s", doc_id, e)
    finally:
        db.close()


@contextmanager
def _heartbeat_during(doc_id: int):
    """解析期间定期刷心跳：MinerU 解析一份长文档可能几分钟，不刷会被前端当成"中断"。

    与排队等待同一口径（间隔取 INGEST_STALL_SECONDS/3），解析结束后停止。
    """
    interval = min(QUEUE_HEARTBEAT_SECONDS, max(1, settings.INGEST_STALL_SECONDS / 3))
    stop = threading.Event()

    def _loop() -> None:
        while not stop.wait(interval):
            _touch_heartbeat(doc_id)

    thread = threading.Thread(target=_loop, name=f"heartbeat-{doc_id}", daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()


def resume_stalled_documents(schedule) -> list:
    """后端启动时找出**确实已经中断**的文档，逐篇交给 schedule 续处理。返回被续处理的文档 id 列表。

    两个条件缺一不可：
    1. `processing_node` 是本机 —— 共享库上另一台后端的文档不能抢；
    2. `heartbeat_at` 已经超过 `INGEST_STALL_SECONDS` 没更新 —— **同一台机器上可能还有别的进程正在处理它**
       （开发机上的另一个后端、pytest、脚本）。2026-09-06 就是漏了这条：跑测试时启动的进程把用户正在导入的文档
       抢过来按测试桩重新解析，删掉了一万九千片真实切片。心跳新鲜 = 有活着的进程在写，一律不碰。
    """
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=settings.INGEST_STALL_SECONDS)
    db = SessionLocal()
    try:
        candidates = db.query(Document).filter(
            Document.status.in_(("uploading", "parsing", "chunking")),
            Document.processing_node == NODE_NAME,
        ).order_by(Document.id).all()
        stalled, alive = [], []
        for doc in candidates:
            last = doc.heartbeat_at or doc.processing_started_at or doc.created_at
            (stalled if last is None or last < cutoff else alive).append(doc.id)
    finally:
        db.close()
    if alive:
        logger.info("跳过 %d 篇心跳仍在更新的文档（另有进程正在处理）：%s", len(alive), alive)
    for doc_id in stalled:
        logger.warning("文档 %s 上次处理被中断（心跳停在 %s 秒前），启动后自动续处理", doc_id, settings.INGEST_STALL_SECONDS)
        schedule(doc_id)
    return stalled


def _resume_start(db, doc: Document, chunks: list, resume: bool) -> int:
    """算出本次从第几片开始：续处理且总数一致就接着已入库的数量；否则清掉已有切片从 0 开始。

    **只统计 / 只删除 source='parsed' 的切片**（docs/15 KB-04 / D-29）：人工新增的切片是独立资产，
    算进"已入库数"会让续处理永远对不上总数、清掉又会丢用户手工补的内容。
    """
    parsed = DocumentChunk.source == "parsed"
    existing = db.query(func.count(DocumentChunk.id)).filter(DocumentChunk.doc_id == doc.id, parsed).scalar() or 0
    if resume and existing and doc.chunk_total == len(chunks) and existing < len(chunks):
        logger.info("文档 %s 续处理：已入库 %d / %d 片，从第 %d 片继续", doc.id, existing, len(chunks), existing)
        return existing
    if existing:
        if resume:
            logger.warning("文档 %s 无法续处理（切片总数 %s → %d 或已完成），清掉 %d 片重来", doc.id, doc.chunk_total, len(chunks), existing)
        db.query(DocumentChunk).filter(DocumentChunk.doc_id == doc.id, parsed).delete(synchronize_session=False)
        db.commit()
    return 0


def _write_batch(db, doc: Document, kb: KnowledgeBase, start: int, batch: list, embedded, degraded_models: set) -> None:
    """把一批已向量化的切片写库并提交，chunk_count / heartbeat_at 随批推进（列表页据此显示进度）。

    向量写进与 `embedded.dim` 对应的那一列，其余维度列留 NULL：pgvector 一列一个定长维度，
    同一行只可能有一个维度有意义（见 app/rag/embedding_dims 的选型说明）。
    这里再核一次维度与切片数：向量服务返回的维度与声明的 spec 不一致时，
    直接写会撞在 pgvector 的列宽上（错误发生在后台线程里，用户只看到文档 failed），
    所以在写库前给一条带上下文的异常。
    """
    if embedded.mode != "model":
        degraded_models.add(embedded.model)
    if not embedding_dims.is_supported(embedded.dim):
        raise ValueError(f"向量维度 {embedded.dim} 不受支持，无法入库：可选 {list(embedding_dims.SUPPORTED_DIMS)}")
    if len(embedded.vectors) != len(batch):
        raise ValueError(f"向量化结果条数 {len(embedded.vectors)} 与切片数 {len(batch)} 不一致，拒绝写库")
    column = embedding_dims.column_name(embedded.dim)
    for offset, (chunk, emb) in enumerate(zip(batch, embedded.vectors)):
        if len(emb) != embedded.dim:
            raise ValueError(f"第 {start + offset} 片的向量维度是 {len(emb)}，与知识库模型声明的 {embedded.dim} 不一致")
        db.add(DocumentChunk(
            doc_id=doc.id,
            kb_id=doc.kb_id,
            content=chunk["content"],
            **{column: emb},
            # 解析产物显式标来源：人工新增的是 manual，重新解析 / 续处理只重建 parsed（D-29）
            source="parsed",
            meta={
                **chunk["meta"],
                "index": start + offset,
                # 入库时的知识库权限快照，只供审计：检索鉴权读知识库行的当前值（改权限不回写这里，见 retriever.kb_allows）
                "kb_id": kb.id,
                "doc_id": doc.id,
                "is_public": kb.is_public,
                "visible_roles": list(kb.visible_roles or []),
                "policy_version": kb.policy_version or 1,
                # 实际使用的向量后端快照：换模型或降级后，能区分哪些切片需要重建索引
                "embedding_mode": embedded.mode,
                "embedding_model": embedded.model,
                "embedding_dim": embedded.dim,
            },
            token_count=max(1, len(chunk["content"])),
        ))
    doc.chunk_count = start + len(batch)
    doc.heartbeat_at = datetime.now(timezone.utc)
    db.commit()


def _embed_checked(texts: list, spec) -> tuple[str, list, EmbeddingResult]:
    """向量化一组文本，做与 _write_batch 同口径的检查：维度在支持集合内、条数与每条的维度都与声明一致。
    返回 (维度列名, 向量列表, 向量化结果)。"""
    result = embed_texts_detailed(texts, spec=spec)
    if not embedding_dims.is_supported(result.dim):
        raise ValueError(f"向量维度 {result.dim} 不受支持，无法入库：可选 {list(embedding_dims.SUPPORTED_DIMS)}")
    if len(result.vectors) != len(texts):
        raise ValueError(f"向量化结果条数 {len(result.vectors)} 与切片数 {len(texts)} 不一致，拒绝写库")
    for vector in result.vectors:
        if len(vector) != result.dim:
            raise ValueError(f"向量维度是 {len(vector)}，与知识库模型声明的 {result.dim} 不一致")
    return embedding_dims.column_name(result.dim), result.vectors, result


def embed_chunk(content: str, spec) -> tuple[str, list, EmbeddingResult]:
    """单条文本向量化（人工新增 / 编辑切片用）：返回 (维度列名, 向量, 向量化结果)。

    与 _write_batch 同一套口径，不另写一套；向量服务降级成 hash 时照常入库并打 WARN，
    由调用方用 set_chunk_vector 写进切片、并在响应里如实告知 embedding_degraded。
    """
    column, vectors, result = _embed_checked([content], spec)
    if result.mode != "model":
        logger.warning("人工切片使用 %s 向量入库（降级）", result.model)
    return column, vectors[0], result


def set_chunk_vector(chunk: DocumentChunk, column: str, vector: list, result: EmbeddingResult) -> None:
    """把切片的向量换成新算的：先清空其他维度列再写当前维度列 —— 同一行只能有一列向量（见 models.DocumentChunk）。

    换过维度后不清，旧维度留下的向量会在库切回旧维度时被当成有效向量检索出来。
    meta 记下算向量用的后端（与 _write_batch 同名的三个键），重建检测（kb_service._rebuild_reason）据此判断要不要重建。
    """
    for name in embedding_dims.all_column_names():
        if name != column:
            setattr(chunk, name, None)
    setattr(chunk, column, vector)
    chunk.meta = {**(chunk.meta or {}), "embedding_mode": result.mode, "embedding_model": result.model,
                  "embedding_dim": result.dim}


# 重新解析时人工切片按批重算向量：人工切片通常只有几条，批大小只为防一篇文档手工补了几百条时单次请求过大
MANUAL_REEMBED_BATCH = 64


def _reembed_manual_chunks(db, doc: Document, spec) -> int:
    """重新解析 / 续处理收尾时，把本文档的人工切片按库当前的向量模型重算，返回重算条数。

    人工切片要保留（D-29），但向量不跟上的话，换过向量模型后它们既检索不到、又永远算在"待重建"里，
    而且没有别的操作能修好。失败照常抛出：文档落 failed、可以重试，与解析切片向量化失败同一处理。
    """
    manual = (db.query(DocumentChunk).options(*embedding_dims.defer_options())
              .filter(DocumentChunk.doc_id == doc.id, DocumentChunk.source == "manual")
              .order_by(DocumentChunk.id).all())
    for start in range(0, len(manual), MANUAL_REEMBED_BATCH):
        batch = manual[start:start + MANUAL_REEMBED_BATCH]
        column, vectors, result = _embed_checked([chunk.content for chunk in batch], spec)
        for chunk, vector in zip(batch, vectors):
            set_chunk_vector(chunk, column, vector, result)
    return len(manual)


def _embed_and_write(db, doc: Document, kb: KnowledgeBase, chunks: list, start_at: int, opts, degraded_models: set,
                     spec) -> int:
    """从第 start_at 片起按 opts 流水化入库，返回本次写入的切片数。

    spec 是知识库绑定的向量模型配置（embedding_model_service.spec_for_kb）：入库与检索必须用同一个模型，
    换模型等于换向量空间，混着用会让余弦距离失去意义。

    线程池只做向量化（不碰 db）；主线程按提交顺序取最早的一批写库。窗口满了才等最早的一批，
    所以最多有 embed_concurrency + write_buffer 批在飞（内存有界：每批 batch_size 条向量）。
    任何一批写库失败：取消还没开始的批，已提交的批保留（续处理接着做），异常交给 _process_document 落 failed。
    """
    written = 0
    pending: deque = deque()
    max_inflight = opts.embed_concurrency + opts.write_buffer
    pool = ThreadPoolExecutor(max_workers=opts.embed_concurrency, thread_name_prefix=f"embed-{doc.id}")

    def _flush_oldest() -> None:
        nonlocal written
        start, batch, future = pending.popleft()
        _write_batch(db, doc, kb, start, batch, future.result(), degraded_models)
        written += len(batch)
        if (start // opts.batch_size) % 20 == 19:
            logger.info("文档 %s 入库进度 %d / %d", doc.id, doc.chunk_count, len(chunks))

    try:
        for start in range(start_at, len(chunks), opts.batch_size):
            batch = chunks[start:start + opts.batch_size]
            texts = [c["content"] for c in batch]
            pending.append((start, batch, pool.submit(embed_texts_detailed, texts, opts.embedding_request_size, spec)))
            if len(pending) >= max_inflight:
                _flush_oldest()
        while pending:
            _flush_oldest()
    finally:
        # 正常结束时所有批都已完成，这里只是回收线程；失败时取消尚未开始的批，正在跑的几批算完即止
        pool.shutdown(wait=False, cancel_futures=True)
    return written


def _process_document(doc_id: int, resume: bool = False) -> None:
    db = SessionLocal()
    try:
        doc = db.get(Document, doc_id)
        if doc is None:
            logger.warning("文档处理跳过：文档 %s 不存在", doc_id)
            return
        kb = db.get(KnowledgeBase, doc.kb_id)
        if kb is None:
            # 文档还在但知识库没了：不继续（后面每处都要用 kb.chunk_size）。留在原状态不置 parsing，
            # 库恢复后重新排队还能接着处理。
            logger.warning("文档处理跳过：知识库 %s 不存在", doc.kb_id)
            return
        doc.status = "parsing"
        doc.processing_node = NODE_NAME
        doc.heartbeat_at = datetime.now(timezone.utc)
        db.commit()

        # 分段规则：有快照用快照（续处理 / 重新解析都读它），没有按知识库当前参数取默认规则（改造前的现状）。
        # 局部 import：chunk_rules 依赖本模块的分片实现，顶层 import 会成环。
        from app.rag.chunk_rules import build_chunks, rules_for_document

        rules = rules_for_document(doc, kb)
        with tempfile.TemporaryDirectory() as tmp:
            # 本地文件名固定，不用上传时的文件名（2026-09-29 前拼 doc.name，以 / 开头的名字会让 join 丢掉 tmp、写到临时目录之外）；
            # 存量文档的 file_type 也来自未清洗的文件名，拼完再确认仍在临时目录内
            local_path = os.path.join(tmp, "source." + (doc.file_type or "bin"))
            if not os.path.realpath(local_path).startswith(os.path.realpath(tmp) + os.sep):
                raise ValueError(f"文件类型不合法：{doc.file_type!r}")
            download_file(doc.file_path, local_path)

            def _mark_chunking() -> None:
                """"解析完成、开始分片"的边界：处理进度页据此从"解析中"切到"切片中"。"""
                doc.status = "chunking"
                db.commit()

            # 解析 + 清洗 + 分段只有一个入口（chunk_rules.build_chunks），预览走的也是它；
            # 解析期间刷心跳：MinerU 处理长文档要几分钟，不刷会被判成"中断"，用户点"继续处理"会重复排队
            with _heartbeat_during(doc_id):
                chunks = build_chunks(local_path, doc.file_type, rules, on_parsed=_mark_chunking)
            start_at = _resume_start(db, doc, chunks, resume)
            # 计划总数、起点与开始时间先落库：前端据此显示百分比、速度（按本次新增的片算）与预计剩余
            doc.chunk_total = len(chunks)
            doc.resume_offset = start_at
            doc.chunk_count = start_at
            doc.processing_started_at = datetime.now(timezone.utc)
            doc.heartbeat_at = doc.processing_started_at
            db.commit()
            if not chunks:
                # 解析成功但一片都没有（扫描版 PDF、空文件、OCR 无结果）：不能标 ready，
                # 否则列表页显示"就绪"，用户却检索不到任何内容，且不知道原因。
                doc.status = "failed"
                doc.chunk_count = 0
                doc.error = _empty_parse_error(doc.file_type)
                doc.finished_at = datetime.now(timezone.utc)
                doc_name, kb_id, parse_error = doc.name, doc.kb_id, doc.error
                db.commit()
                logger.warning("文档 %s 解析后无有效切片，标记为 failed：%s", doc_id, doc.error)
                # 站内告警（docs/15 OP-11）：旁路写，失败只记 ERROR，不影响文档状态
                alerts.document_parse_failed(doc_id, doc_name, kb_id, parse_error)
                return

            # 向量化与写库流水化：线程池按 embed_concurrency 并发请求向量服务，主线程按批的先后顺序写库提交。
            # 必须按顺序提交 —— 续处理靠"已入库的切片数"当起点，乱序提交会让这个数对不上实际缺口。
            # 同时在飞的批数 = 并发数 + 写库缓冲：写库慢时模型不停，模型慢时写库等；两者都为最小值即退化成原来的串行。
            opts = settings_service.ingest_options(db)
            # 知识库绑定的向量模型：入库与检索必须同一个模型，否则切片向量与查询向量不在同一空间
            spec = embedding_model_service.spec_for_kb(db, kb)
            degraded_models: set = set()
            started = time.perf_counter()
            written = _embed_and_write(db, doc, kb, chunks, start_at, opts, degraded_models, spec)
            # 人工切片跟着库当前的向量模型重算（与下面置 ready 同一次提交）
            reembedded = _reembed_manual_chunks(db, doc, spec)
            if reembedded:
                logger.info("文档 %s 的 %d 条人工切片已按当前向量模型重算", doc_id, reembedded)
            if degraded_models:
                # 降级入库的切片检索质量不如真实向量，meta 里记下来，排查"检索不准"时能立刻定位
                logger.warning("文档 %s 有切片使用 %s 向量入库（降级）", doc_id, "/".join(sorted(degraded_models)))

            doc.status = "ready"
            doc.error = None
            doc.finished_at = datetime.now(timezone.utc)
            db.commit()
            elapsed = max(time.perf_counter() - started, 1e-6)
            logger.info("文档 %s 处理完成：%d 个切片（本次入库 %d 片，%.1f 片/秒，并发 %d × 每请求 %d 条，批 %d，缓冲 %d），向量后端 %s",
                        doc_id, len(chunks), written, written / elapsed, opts.embed_concurrency, opts.embedding_request_size, opts.batch_size, opts.write_buffer,
                        "/".join(sorted(degraded_models)) if degraded_models else "model")
    except Exception as e:
        logger.exception("文档 %s 处理失败", doc_id)
        # 异常可能发生在 commit 中途，事务已不可用，必须先回滚再重新取一次文档写失败状态
        db.rollback()
        failed_doc = db.get(Document, doc_id)
        if failed_doc is not None:
            failed_doc.status = "failed"
            failed_doc.error = str(e)[:1000]
            failed_doc.finished_at = datetime.now(timezone.utc)
            doc_name, kb_id, parse_error = failed_doc.name, failed_doc.kb_id, failed_doc.error
            db.commit()
            # 站内告警（docs/15 OP-11）：旁路写，失败只记 ERROR；文档状态已经落库，不受影响
            alerts.document_parse_failed(doc_id, doc_name, kb_id, parse_error)
    finally:
        db.close()
