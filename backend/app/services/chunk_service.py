"""切片的人工干预（docs/15 KB-04）：查看 / 搜索、新增、编辑（重算向量）、启停、删除与批量。

为什么单独一个服务文件：kb_service 已经承载知识库、文档、权限、导出等多块逻辑，切片的人工维护
（含向量化、审计、批量）自成一组；知识库与文档本身的逻辑仍留在 kb_service，这里只做切片。

几条口径：
- 知识库与文档的可见性沿用 kb_service._get_document：看不到的知识库一律 404「知识库不存在」，
  切片不属于该文档一律 404「切片不存在」——不暴露别的文档有没有这条切片。
- 文档处理中（uploading / parsing / chunking）不能改切片：此时管道正在按批写入，人工改动会和
  续处理、总数核对打架；文案与 prepare_reprocess 一致。
- 人工新增的切片 source='manual'、meta 不写 index（index 是解析产物在原文里的定位序号），
  重新解析 / 续处理只重建 source='parsed' 的切片（D-29）。
- 向量列的选择与降级处理复用 pipeline.embed_chunk，不另写一套。
- 审计：写操作逐条记录；record_audit 自带 commit，所以一律先 flush、再序列化、最后审计。
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.core.audit import record_audit
from app.core.exceptions import BizError
from app.core.pagination import PageParams, paginate
from app.core.sql_like import contains_pattern
from app.db.models import Document, DocumentChunk, KnowledgeBase, User
from app.db.session import rows_to_dict
from app.rag import pipeline
from app.services import embedding_model_service, kb_service

# 切片正文：去首尾空白后 1～8000 字。上限与前端输入框一致，超了直接 422，不静默截断。
CHUNK_CONTENT_MAX = 8000
# 切片来源（document_chunks.source）：解析产物与人工新增
CHUNK_SOURCES = ("parsed", "manual")


def _clean_content(content: str) -> str:
    """校验并规整切片正文：去首尾空白后必须非空、不超上限（服务端是校验的唯一权威）。"""
    text = (content or "").strip()
    if not text:
        raise BizError(422, "切片内容不能为空")
    if len(text) > CHUNK_CONTENT_MAX:
        raise BizError(422, f"切片内容不能超过 {CHUNK_CONTENT_MAX} 字")
    return text


def _ensure_editable(doc) -> None:
    """文档处理中不能改切片：管道正在写入，人工改动会与续处理 / 总数核对冲突。"""
    if doc.status not in ("ready", "failed"):
        raise BizError(400, "文档正在处理中，请稍后再试")


def _get_chunk(db: Session, doc, chunk_id: int) -> DocumentChunk:
    """取该文档下的切片；不存在或不属于该文档都是 404「切片不存在」。"""
    chunk = db.query(DocumentChunk).filter(
        DocumentChunk.id == chunk_id, DocumentChunk.doc_id == doc.id).first()
    if chunk is None:
        raise BizError(404, "切片不存在")
    return chunk


def _chunk_dict(c: DocumentChunk, username: str | None = None) -> dict:
    return {
        "id": c.id,
        "content": c.content,
        "meta": c.meta or {},
        "token_count": c.token_count,
        "is_enabled": c.is_enabled,
        "source": c.source,
        "created_at": c.created_at.isoformat() if c.created_at else None,
        "updated_at": c.updated_at.isoformat() if c.updated_at else None,
        "updated_by": c.updated_by,
        "updated_by_username": username,
    }


def _usernames(db: Session, chunks: list[DocumentChunk]) -> dict[int, str]:
    """一页切片的修改人用户名：一次 IN 查询装配，不逐条查（docs/06 禁 N+1）。"""
    ids = {c.updated_by for c in chunks if c.updated_by}
    return rows_to_dict(db.query(User.id, User.username).filter(User.id.in_(ids)).all()) if ids else {}


def list_chunks(db: Session, kb_id: int, doc_id: int, user: User, params: PageParams,
                q: str | None = None, is_enabled: bool | None = None, source: str | None = None) -> dict:
    """分页列出文档切片（按 id 升序），可按正文包含匹配、启停、来源筛选。

    q 按字面量包含匹配（% _ \\ 不当通配符，见 core.sql_like）；附 doc_id / doc_name 供前端详情展示。
    """
    doc = kb_service._get_document(db, kb_id, doc_id, user.role)
    if source is not None and source not in CHUNK_SOURCES:
        raise BizError(422, f"切片来源只支持 {' / '.join(CHUNK_SOURCES)}")
    query = db.query(DocumentChunk).filter(DocumentChunk.doc_id == doc.id)
    if q:
        query = query.filter(DocumentChunk.content.ilike(contains_pattern(q), escape="\\"))
    if is_enabled is not None:
        query = query.filter(DocumentChunk.is_enabled.is_(is_enabled))
    if source is not None:
        query = query.filter(DocumentChunk.source == source)
    page = paginate(query.order_by(DocumentChunk.id), params)
    usernames = _usernames(db, page["items"])
    page["items"] = [_chunk_dict(c, usernames.get(c.updated_by)) for c in page["items"]]
    return {**page, "doc_id": doc.id, "doc_name": doc.name}


def create_chunk(db: Session, kb_id: int, doc_id: int, content: str, user: User) -> dict:
    """人工新增一条切片：同步向量化后写库，source='manual'。

    向量服务降级成 hash 时照常入库（与 pipeline 一致），响应里 embedding_degraded=true 如实告知，
    meta 记下实际用的后端，重建检测（_rebuild_reason）据此识别。
    """
    doc = kb_service._get_document(db, kb_id, doc_id, user.role)
    _ensure_editable(doc)
    text = _clean_content(content)
    kb = db.get(KnowledgeBase, kb_id)
    spec = embedding_model_service.spec_for_kb(db, kb)
    column, vector, result = pipeline.embed_chunk(text, spec)
    chunk = DocumentChunk(
        doc_id=doc.id,
        kb_id=doc.kb_id,
        content=text,
        source="manual",
        is_enabled=True,
        token_count=max(1, len(text)),
        meta={
            "source": "manual",
            "embedding_mode": result.mode,
            "embedding_model": result.model,
            "embedding_dim": result.dim,
        },
        **{column: vector},
    )
    db.add(chunk)
    db.flush()
    payload = {**_chunk_dict(chunk, user.username), "embedding_degraded": result.mode != "model"}
    record_audit(db, user, "create", "document_chunk", chunk.id,
                 detail={"kb_id": kb_id, "doc_id": doc.id, "content_chars": len(text)})
    return payload


def update_chunk(db: Session, kb_id: int, doc_id: int, chunk_id: int, content: str | None,
                 is_enabled: bool | None, user: User) -> dict:
    """编辑切片：content 变化才重算向量并覆盖对应维度列；is_enabled 只改启停。

    解析切片也能编辑，source 不变（编辑过的解析切片在新原文里边界对不齐，下次重新解析按 D-29 重建）。
    只有至少一个字段真的变了才写 updated_at / updated_by 与审计。
    """
    doc = kb_service._get_document(db, kb_id, doc_id, user.role)
    _ensure_editable(doc)
    chunk = _get_chunk(db, doc, chunk_id)
    changed: list[str] = []
    degraded = False
    if content is not None:
        text = _clean_content(content)
        if text != chunk.content:
            kb = db.get(KnowledgeBase, kb_id)
            spec = embedding_model_service.spec_for_kb(db, kb)
            column, vector, result = pipeline.embed_chunk(text, spec)
            # 清掉其他维度列再写当前列，并记下算向量用的后端（见 pipeline.set_chunk_vector）
            pipeline.set_chunk_vector(chunk, column, vector, result)
            chunk.content = text
            chunk.token_count = max(1, len(text))
            changed.append("content")
            degraded = result.mode != "model"
    if is_enabled is not None and is_enabled != chunk.is_enabled:
        chunk.is_enabled = is_enabled
        changed.append("is_enabled")
    if not changed:
        return {**_chunk_dict(chunk, user.username), "embedding_degraded": degraded}
    chunk.updated_at = datetime.now(timezone.utc)
    chunk.updated_by = user.id
    db.flush()
    payload = {**_chunk_dict(chunk, user.username), "embedding_degraded": degraded}
    detail: dict = {"kb_id": kb_id, "doc_id": doc.id, "fields": changed}
    if "content" in changed:
        detail["content_chars"] = len(chunk.content)
    record_audit(db, user, "update", "document_chunk", chunk.id, detail=detail)
    return payload


def delete_chunk(db: Session, kb_id: int, doc_id: int, chunk_id: int, user: User) -> None:
    """删除一条切片（人工与解析切片都可删）；写审计 delete。"""
    doc = kb_service._get_document(db, kb_id, doc_id, user.role)
    _ensure_editable(doc)
    chunk = _get_chunk(db, doc, chunk_id)
    parsed = chunk.source == "parsed"
    db.delete(chunk)
    if parsed:
        # chunk_count 是解析写入的切片数（文档列表显示它）：删解析切片要同步减，否则列表里的数比实际多。
        # 原子更新而不是读出来减一再写回：并发删两条时不会只减一次
        db.query(Document).filter(Document.id == doc.id, Document.chunk_count > 0).update(
            {Document.chunk_count: Document.chunk_count - 1}, synchronize_session=False)
    db.flush()
    record_audit(db, user, "delete", "document_chunk", chunk_id,
                 detail={"kb_id": kb_id, "doc_id": doc.id})


def apply_batch_action(db: Session, kb_id: int, doc_id: int, chunk_id: int, action: str, user: User) -> None:
    """切片批量操作的单条执行（enable / disable / delete），由路由的 run_batch 逐条调用。"""
    if action == "delete":
        delete_chunk(db, kb_id, doc_id, chunk_id, user)
        return
    update_chunk(db, kb_id, doc_id, chunk_id, None, action == "enable", user)
