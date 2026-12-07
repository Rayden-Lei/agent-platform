"""切片与文档的人工干预（docs/15 KB-04 / D-29）：切片搜索 / 新增 / 编辑（重算向量）/ 启停 / 删除 / 批量，
文档启停、详情与原文件下载；两路召回按启停过滤；重新解析与续处理保留人工切片；审计不含正文；鉴权。

向量化全部打桩（pipeline.embed_texts_detailed / retriever.embed_query），不连真实向量服务；
切片直接用 ORM 插入，不连 MinIO。参照 test_kb_export.py 与 test_embedding_dims.py 的造数方式。
"""
from __future__ import annotations

import uuid
from urllib.parse import quote

import pytest

from app.config import settings
from app.db.models import Document, DocumentChunk, KnowledgeBase, User
from app.db.session import SessionLocal
from app.rag import embedding_dims, pipeline, retriever
from app.rag.embeddings import EmbeddingResult
from app.services import embedding_model_service, kb_service

KB = "/api/v1/knowledge-bases"
DIM = settings.EMBEDDING_DIM
MANUAL = "手工补的 FAQ：报销需要发票原件"


def _uid() -> str:
    return uuid.uuid4().hex[:6]


def _create_kb(client, headers, embedding_model, *, is_public: bool = True, visible_roles: list | None = None) -> int:
    created = client.post(KB, headers=headers, json={
        "name": "pytest-chunk-" + _uid(), "embedding_model_id": embedding_model["id"],
        "chunk_size": 200, "chunk_overlap": 0, "is_public": is_public, "visible_roles": visible_roles or [],
    })
    assert created.status_code == 200, created.text
    return created.json()["id"]


def _add_doc(kb_id: int, *, status: str = "ready", name: str = "pytest-chunk.txt") -> Document:
    db = SessionLocal()
    try:
        doc = Document(kb_id=kb_id, name=name, file_path="pytest/unused.txt", file_type="txt", status=status)
        db.add(doc)
        db.commit()
        db.refresh(doc)
        db.expunge(doc)
        return doc
    finally:
        db.close()


def _add_chunk(doc: Document, content: str, *, source: str = "parsed", is_enabled: bool = True,
               vector: float = 0.1, meta: dict | None = None, updated_by: int | None = None) -> int:
    db = SessionLocal()
    try:
        chunk = DocumentChunk(
            doc_id=doc.id, kb_id=doc.kb_id, content=content, source=source, is_enabled=is_enabled,
            token_count=max(1, len(content)), meta=meta or {},
            **{embedding_dims.column_name(DIM): [vector] * DIM},
        )
        if updated_by:
            chunk.updated_by = updated_by
        db.add(chunk)
        db.commit()
        return chunk.id
    finally:
        db.close()


def _stub_embed(monkeypatch, mode: str = "model"):
    """向量化替身：同一文本得到稳定向量、不同文本得到不同向量（用来断言"改了内容才重算"）。"""
    def _fake(texts, request_size=None, spec=None):
        vectors = [[((sum(map(ord, t)) % 7) + 1) / 10.0] * spec.dim for t in texts]
        return EmbeddingResult(vectors, mode, "hash-fallback" if mode == "hash" else spec.model, spec.dim)
    monkeypatch.setattr(pipeline, "embed_texts_detailed", _fake)


def _admin_id() -> int:
    db = SessionLocal()
    try:
        return db.query(User).filter(User.username == "admin").one().id
    finally:
        db.close()


def _chunk_row(chunk_id: int) -> DocumentChunk:
    db = SessionLocal()
    try:
        return db.get(DocumentChunk, chunk_id)
    finally:
        db.close()


def _collect(kb_id: int, query: str, monkeypatch, *, mode: str = "hybrid", top_k: int = 1) -> list:
    """直接调召回层，分别验证向量一路与关键词一路；查询向量打桩为 [1.0] * dim。"""
    monkeypatch.setattr(retriever, "embed_query", lambda text, spec=None: [1.0] * spec.dim)
    db = SessionLocal()
    try:
        kb = db.get(KnowledgeBase, kb_id)
        spec = embedding_model_service.spec_for_kb(db, kb)
        column = embedding_dims.orm_column(spec.dim)
        return retriever._collect_candidates(db, kb_id, query, top_k, mode, spec, column)
    finally:
        db.close()


def _audits(client, headers, *, resource: str, resource_id: int, action: str | None = None) -> list:
    params = {"resource": resource, "resource_id": resource_id, "page_size": 50}
    if action:
        params["action"] = action
    return client.get("/api/v1/audit-logs", headers=headers, params=params).json()["items"]


@pytest.fixture
def developer_headers(client, auth_headers):
    username = "pytest-chunk-dev-" + _uid()
    created = client.post("/api/v1/users", headers=auth_headers,
                          json={"username": username, "password": "dev12345", "role": "developer"})
    assert created.status_code == 200, created.text
    token = client.post("/api/v1/auth/login", json={"username": username, "password": "dev12345"}).json()["token"]
    yield {"Authorization": "Bearer " + token}
    client.delete(f"/api/v1/users/{created.json()['id']}", headers=auth_headers)


def test_list_chunks_search_and_filters(client, auth_headers, embedding_model):
    """切片列表：正文包含匹配按字面量、可按启停与来源筛选，每项带启停 / 来源 / 修改人用户名。"""
    kb_id = _create_kb(client, auth_headers, embedding_model)
    try:
        doc = _add_doc(kb_id)
        admin_id = _admin_id()
        a = _add_chunk(doc, "100% 完成率", meta={"index": 0}, updated_by=admin_id)
        b = _add_chunk(doc, "1000 完成率", meta={"index": 1})
        c = _add_chunk(doc, "手工新增", source="manual", is_enabled=False)
        base = f"{KB}/{kb_id}/documents/{doc.id}/chunks"

        res = client.get(base, headers=auth_headers)
        assert res.status_code == 200, res.text
        items = res.json()["items"]
        assert [i["id"] for i in items] == [a, b, c], "仍按 id 升序"
        assert items[0]["updated_by_username"] == "admin"
        assert items[2]["source"] == "manual" and items[2]["is_enabled"] is False

        # % 必须按字面量匹配：不转义会把 b（1000）也捞回来
        res = client.get(base, headers=auth_headers, params={"q": "100%"})
        assert [i["id"] for i in res.json()["items"]] == [a]
        assert client.get(base, headers=auth_headers, params={"is_enabled": "false"}).json()["items"][0]["id"] == c
        assert client.get(base, headers=auth_headers, params={"source": "manual"}).json()["items"][0]["id"] == c
        assert client.get(base, headers=auth_headers, params={"source": "bogus"}).status_code == 422
    finally:
        client.delete(f"{KB}/{kb_id}", headers=auth_headers)


def test_create_chunk_validates_content_and_writes_vector(client, auth_headers, embedding_model, monkeypatch):
    """新增：空 / 全空白 / 8001 字 422；成功时 source=manual、meta 不带 index、向量写入本库维度列。"""
    _stub_embed(monkeypatch)
    kb_id = _create_kb(client, auth_headers, embedding_model)
    try:
        doc = _add_doc(kb_id)
        url = f"{KB}/{kb_id}/documents/{doc.id}/chunks"
        assert client.post(url, headers=auth_headers, json={"content": ""}).status_code == 422
        assert client.post(url, headers=auth_headers, json={"content": "   "}).status_code == 422
        assert client.post(url, headers=auth_headers, json={"content": "x" * 8001}).status_code == 422
        res = client.post(url, headers=auth_headers, json={"content": "  " + MANUAL + "  "})
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["content"] == MANUAL, "去首尾空白"
        assert body["source"] == "manual" and body["is_enabled"] is True
        assert body["embedding_degraded"] is False
        assert body["meta"]["source"] == "manual" and "index" not in body["meta"], "人工切片不写原文序号"
        assert _chunk_row(body["id"]).__getattribute__(embedding_dims.column_name(DIM)) is not None
        audit = _audits(client, auth_headers, resource="document_chunk", resource_id=body["id"], action="create")
        assert len(audit) == 1
        assert audit[0]["detail"] == {"kb_id": kb_id, "doc_id": doc.id, "content_chars": len(MANUAL)}
        assert MANUAL not in str(audit[0]["detail"]), "审计 detail 不放切片正文"
        # 向量服务降级成 hash 时仍入库，响应如实告知、meta 记下实际后端
        _stub_embed(monkeypatch, mode="hash")
        res = client.post(url, headers=auth_headers, json={"content": MANUAL + "（降级）"})
        assert res.json()["embedding_degraded"] is True and res.json()["meta"]["embedding_mode"] == "hash"
    finally:
        client.delete(f"{KB}/{kb_id}", headers=auth_headers)


def test_update_chunk_recomputes_vector_only_on_content_change(client, auth_headers, embedding_model, monkeypatch):
    """只改启停不重算向量；改内容才重算并更新 token_count / updated_by / 审计 fields。"""
    _stub_embed(monkeypatch)
    kb_id = _create_kb(client, auth_headers, embedding_model)
    try:
        doc = _add_doc(kb_id)
        chunk_id = _add_chunk(doc, "旧内容", vector=0.9)
        url = f"{KB}/{kb_id}/documents/{doc.id}/chunks/{chunk_id}"
        res = client.put(url, headers=auth_headers, json={"is_enabled": False})
        assert res.status_code == 200, res.text
        row = _chunk_row(chunk_id)
        assert row.is_enabled is False and row.content == "旧内容"
        assert row.__getattribute__(embedding_dims.column_name(DIM))[0] == pytest.approx(0.9), "启停不能重算向量"
        assert row.updated_by == _admin_id()
        assert _audits(client, auth_headers, resource="document_chunk", resource_id=chunk_id)[0]["detail"]["fields"] == ["is_enabled"]
        res = client.put(url, headers=auth_headers, json={"content": "全新的内容"})
        assert res.status_code == 200, res.text
        row = _chunk_row(chunk_id)
        assert row.content == "全新的内容" and row.token_count == len("全新的内容")
        assert row.__getattribute__(embedding_dims.column_name(DIM))[0] != pytest.approx(0.9), "改内容必须重算向量"
        updates = _audits(client, auth_headers, resource="document_chunk", resource_id=chunk_id, action="update")
        assert updates[0]["detail"] == {"kb_id": kb_id, "doc_id": doc.id, "fields": ["content"], "content_chars": 5}

        assert client.put(url, headers=auth_headers, json={}).status_code == 422, "一个字段都不给 422"
    finally:
        client.delete(f"{KB}/{kb_id}", headers=auth_headers)


def test_update_content_clears_vectors_of_other_dimensions(client, auth_headers, embedding_model, monkeypatch):
    """改内容重算向量时清掉其他维度列：同一行只能有一列向量（models.DocumentChunk 的约定）。

    此前只覆盖当前维度列：库换过向量模型维度后，旧维度留下的残留向量在切回旧维度时会被当成有效向量检索出来。
    """
    _stub_embed(monkeypatch)
    other_dim = next(d for d in embedding_dims.SUPPORTED_DIMS if d != DIM)
    kb_id = _create_kb(client, auth_headers, embedding_model)
    try:
        doc = _add_doc(kb_id)
        chunk_id = _add_chunk(doc, "旧内容")
        db = SessionLocal()
        try:
            setattr(db.get(DocumentChunk, chunk_id), embedding_dims.column_name(other_dim), [0.5] * other_dim)
            db.commit()
        finally:
            db.close()
        res = client.put(f"{KB}/{kb_id}/documents/{doc.id}/chunks/{chunk_id}", headers=auth_headers, json={"content": "新内容"})
        assert res.status_code == 200, res.text
        row = _chunk_row(chunk_id)
        assert getattr(row, embedding_dims.column_name(other_dim)) is None, "其他维度的残留向量必须清掉"
        assert getattr(row, embedding_dims.column_name(DIM)) is not None
    finally:
        client.delete(f"{KB}/{kb_id}", headers=auth_headers)


def test_deleting_parsed_chunk_decrements_document_chunk_count(client, auth_headers, embedding_model):
    """删解析切片同步减文档的 chunk_count（解析写入数）；删人工切片不动它。此前删完列表里的切片数比实际多。"""
    kb_id = _create_kb(client, auth_headers, embedding_model)
    try:
        doc = _add_doc(kb_id)
        parsed = [_add_chunk(doc, f"解析片{i}", meta={"index": i}) for i in range(2)]
        manual = _add_chunk(doc, MANUAL, source="manual")
        db = SessionLocal()
        try:
            db.get(Document, doc.id).chunk_count = 2
            db.commit()
        finally:
            db.close()

        def chunk_count() -> int:
            check = SessionLocal()
            try:
                return check.get(Document, doc.id).chunk_count
            finally:
                check.close()

        base = f"{KB}/{kb_id}/documents/{doc.id}/chunks"
        assert client.delete(f"{base}/{parsed[0]}", headers=auth_headers).status_code == 200
        assert chunk_count() == 1
        assert client.delete(f"{base}/{manual}", headers=auth_headers).status_code == 200
        assert chunk_count() == 1, "人工切片不算在 chunk_count 里"
        res = client.post(f"{base}/batch", headers=auth_headers, json={"ids": [parsed[1]], "action": "delete"})
        assert res.status_code == 200 and res.json()["succeeded"] == [parsed[1]]
        assert chunk_count() == 0
    finally:
        client.delete(f"{KB}/{kb_id}", headers=auth_headers)


def test_delete_chunk_and_audit(client, auth_headers, embedding_model):
    """删除切片：行消失、写一条 delete 审计（detail 不含正文）。"""
    kb_id = _create_kb(client, auth_headers, embedding_model)
    try:
        doc = _add_doc(kb_id)
        chunk_id = _add_chunk(doc, MANUAL, source="manual")
        res = client.delete(f"{KB}/{kb_id}/documents/{doc.id}/chunks/{chunk_id}", headers=auth_headers)
        assert res.status_code == 200, res.text
        assert _chunk_row(chunk_id) is None
        audit = _audits(client, auth_headers, resource="document_chunk", resource_id=chunk_id, action="delete")
        assert audit[0]["detail"] == {"kb_id": kb_id, "doc_id": doc.id}
    finally:
        client.delete(f"{KB}/{kb_id}", headers=auth_headers)


def test_chunk_not_belonging_to_document_is_404(client, auth_headers, embedding_model):
    """切片不属于该文档 → 404「切片不存在」，编辑 / 删除 / 批量都一样。"""
    kb_id = _create_kb(client, auth_headers, embedding_model)
    try:
        doc = _add_doc(kb_id, name="a.txt")
        other = _add_doc(kb_id, name="b.txt")
        foreign = _add_chunk(other, MANUAL)
        base = f"{KB}/{kb_id}/documents/{doc.id}/chunks"
        res = client.put(f"{base}/{foreign}", headers=auth_headers, json={"is_enabled": False})
        assert res.status_code == 404 and res.json()["detail"] == "切片不存在"
        assert client.delete(f"{base}/{foreign}", headers=auth_headers).status_code == 404
    finally:
        client.delete(f"{KB}/{kb_id}", headers=auth_headers)


def test_slice_writes_rejected_while_document_processing(client, auth_headers, embedding_model, monkeypatch):
    """文档处理中（非 ready / failed）时，新增 / 编辑 / 删除 / 批量一律 400，与 prepare_reprocess 同文案。"""
    _stub_embed(monkeypatch)
    kb_id = _create_kb(client, auth_headers, embedding_model)
    try:
        doc = _add_doc(kb_id, status="parsing")
        chunk_id = _add_chunk(doc, MANUAL)
        base = f"{KB}/{kb_id}/documents/{doc.id}/chunks"
        detail = "文档正在处理中，请稍后再试"
        assert client.post(base, headers=auth_headers, json={"content": "x"}).json()["detail"] == detail
        assert client.put(f"{base}/{chunk_id}", headers=auth_headers, json={"is_enabled": False}).json()["detail"] == detail
        assert client.delete(f"{base}/{chunk_id}", headers=auth_headers).json()["detail"] == detail
        batch = client.post(f"{base}/batch", headers=auth_headers, json={"ids": [chunk_id], "action": "disable"})
        assert batch.json()["failed"][0]["detail"] == detail
    finally:
        client.delete(f"{KB}/{kb_id}", headers=auth_headers)


def test_batch_enable_disable_delete_and_partial_failure(client, auth_headers, embedding_model):
    """批量：逐条独立，成功进 succeeded、不属于本文档的进 failed；启停 / 删除分别生效并各写审计。"""
    kb_id = _create_kb(client, auth_headers, embedding_model)
    try:
        doc = _add_doc(kb_id, name="a.txt")
        other = _add_doc(kb_id, name="b.txt")
        one = _add_chunk(doc, "一")
        two = _add_chunk(doc, "二")
        foreign = _add_chunk(other, "别的文档")
        base = f"{KB}/{kb_id}/documents/{doc.id}/chunks"
        res = client.post(f"{base}/batch", headers=auth_headers,
                          json={"ids": [one, two, foreign], "action": "disable"})
        body = res.json()
        assert body["succeeded"] == [one, two]
        assert body["failed"] == [{"id": foreign, "detail": "切片不存在"}]
        assert _chunk_row(one).is_enabled is False and _chunk_row(two).is_enabled is False
        res = client.post(f"{base}/batch", headers=auth_headers, json={"ids": [one], "action": "enable"})
        assert res.json()["succeeded"] == [one] and _chunk_row(one).is_enabled is True

        res = client.post(f"{base}/batch", headers=auth_headers, json={"ids": [two], "action": "delete"})
        assert res.json()["succeeded"] == [two] and _chunk_row(two) is None
        assert len(_audits(client, auth_headers, resource="document_chunk", resource_id=two, action="delete")) == 1
    finally:
        client.delete(f"{KB}/{kb_id}", headers=auth_headers)


def test_document_detail_enable_and_manual_count(client, auth_headers, embedding_model):
    """文档列表与详情都带 is_enabled、manual_chunk_count；PUT 启停写 enable / disable 审计；缺字段 422。"""
    kb_id = _create_kb(client, auth_headers, embedding_model)
    try:
        doc = _add_doc(kb_id)
        _add_chunk(doc, "解析片")
        _add_chunk(doc, MANUAL, source="manual")
        _add_chunk(doc, "手工第二片", source="manual")
        db = SessionLocal()
        try:
            row = db.get(Document, doc.id)
            row.chunk_count = 1
            db.commit()
        finally:
            db.close()

        listed = client.get(f"{KB}/{kb_id}/documents", headers=auth_headers).json()["items"]
        item = next(i for i in listed if i["id"] == doc.id)
        assert item["manual_chunk_count"] == 2 and item["is_enabled"] is True and item["chunk_count"] == 1
        detail = client.get(f"{KB}/{kb_id}/documents/{doc.id}", headers=auth_headers)
        assert detail.status_code == 200, detail.text
        assert detail.json()["manual_chunk_count"] == 2

        assert client.put(f"{KB}/{kb_id}/documents/{doc.id}", headers=auth_headers, json={}).status_code == 422
        res = client.put(f"{KB}/{kb_id}/documents/{doc.id}", headers=auth_headers, json={"is_enabled": False})
        assert res.status_code == 200 and res.json()["is_enabled"] is False
        audit = _audits(client, auth_headers, resource="document", resource_id=doc.id, action="disable")
        assert audit[0]["detail"] == {"kb_id": kb_id, "name": doc.name}
    finally:
        client.delete(f"{KB}/{kb_id}", headers=auth_headers)


def test_download_original_file_streams_and_audits(client, auth_headers, embedding_model, monkeypatch):
    """下载：流式返回原文件字节，Content-Type 按类型、filename* 带 UTF-8 中文名；对象不存在 404。"""
    kb_id = _create_kb(client, auth_headers, embedding_model)
    try:
        name = "测试 文档.txt"
        doc = _add_doc(kb_id, name=name)
        payload = b"pytest-original-bytes"
        monkeypatch.setattr(kb_service, "stat_object", lambda object_name: {"size": len(payload), "content_type": None})
        monkeypatch.setattr(kb_service, "iter_object", lambda object_name: iter([payload[:5], payload[5:]]))
        res = client.get(f"{KB}/{kb_id}/documents/{doc.id}/download", headers=auth_headers)
        assert res.status_code == 200, res.text
        assert res.content == payload
        assert res.headers["content-type"].startswith("text/plain")
        disposition = res.headers["content-disposition"]
        assert "attachment;" in disposition and "filename*=UTF-8''" in disposition
        assert quote(name, safe="") in disposition, "中文文件名要按 RFC 5987 编码"
        assert len(_audits(client, auth_headers, resource="document", resource_id=doc.id, action="download")) == 1

        monkeypatch.setattr(kb_service, "stat_object", lambda object_name: None)
        res = client.get(f"{KB}/{kb_id}/documents/{doc.id}/download", headers=auth_headers)
        assert res.status_code == 404 and res.json()["detail"] == "原文件不存在"
    finally:
        client.delete(f"{KB}/{kb_id}", headers=auth_headers)


def test_vector_recall_excludes_disabled_chunk_and_returns_after_enable(client, auth_headers, embedding_model, monkeypatch):
    """向量一路：停用的切片即使最相似也召不到；启用后立刻能召到。"""
    kb_id = _create_kb(client, auth_headers, embedding_model)
    try:
        doc = _add_doc(kb_id)
        disabled = _add_chunk(doc, "最相似但已停用", vector=1.0, is_enabled=False)
        enabled = _add_chunk(doc, "次相似", vector=0.9)

        ids = {c["chunk"].id for c in _collect(kb_id, "任意查询", monkeypatch, mode="vector")}
        assert disabled not in ids and enabled in ids

        client.put(f"{KB}/{kb_id}/documents/{doc.id}/chunks/{disabled}", headers=auth_headers, json={"is_enabled": True})
        ids = {c["chunk"].id for c in _collect(kb_id, "任意查询", monkeypatch, mode="vector")}
        assert disabled in ids, "启用后必须能召回"
    finally:
        client.delete(f"{KB}/{kb_id}", headers=auth_headers)


def test_keyword_recall_excludes_disabled_chunk_and_returns_after_enable(client, auth_headers, embedding_model, monkeypatch):
    """关键词一路：向量路径够不到的停用切片，关键词也召不到；启用后由关键词召回。

    构造：停用片向量与查询相反（向量 top3 够不到），3 条填充片占据向量名额；查询只命中停用片的唯一关键词。
    """
    kb_id = _create_kb(client, auth_headers, embedding_model)
    try:
        doc = _add_doc(kb_id)
        disabled = _add_chunk(doc, "ALPHAUNIQUE 停用片段", vector=-1.0, is_enabled=False)
        for i in range(3):
            _add_chunk(doc, f"填充内容{i}", vector=1.0)

        candidates = _collect(kb_id, "ALPHAUNIQUE", monkeypatch, mode="hybrid")
        assert disabled not in {c["chunk"].id for c in candidates}, "关键词一路也要排除停用切片"

        client.put(f"{KB}/{kb_id}/documents/{doc.id}/chunks/{disabled}", headers=auth_headers, json={"is_enabled": True})
        candidates = _collect(kb_id, "ALPHAUNIQUE", monkeypatch, mode="hybrid")
        hit = next(c for c in candidates if c["chunk"].id == disabled)
        assert hit["keyword_rank"] > 0 and "alphaunique" in hit["matched"], "启用后由关键词一路召回"
    finally:
        client.delete(f"{KB}/{kb_id}", headers=auth_headers)


def test_disabled_document_chunks_are_not_retrieved(client, auth_headers, embedding_model, monkeypatch):
    """停用文档后其全部切片两路都召不到；检索评测接口与召回函数同一套逻辑。"""
    kb_id = _create_kb(client, auth_headers, embedding_model)
    try:
        doc = _add_doc(kb_id)
        chunk_id = _add_chunk(doc, "文档停用测试内容", vector=1.0)
        monkeypatch.setattr(settings, "RERANK_PROVIDER", "")
        monkeypatch.setattr(retriever, "embed_query", lambda text, spec=None: [1.0] * spec.dim)
        assert client.post(f"{KB}/{kb_id}/search", headers=auth_headers, json={"query": "文档停用测试内容"}).json()["items"]

        client.put(f"{KB}/{kb_id}/documents/{doc.id}", headers=auth_headers, json={"is_enabled": False})
        assert _collect(kb_id, "文档停用测试内容", monkeypatch, mode="vector") == []
        assert client.post(f"{KB}/{kb_id}/search", headers=auth_headers, json={"query": "文档停用测试内容"}).json()["items"] == []
    finally:
        client.delete(f"{KB}/{kb_id}", headers=auth_headers)


def test_reprocess_rebuilds_parsed_and_keeps_manual(client, auth_headers, embedding_model, monkeypatch):
    """重新解析只删 parsed，人工切片保留；重建后解析切片按新原文重新写入。"""
    _stub_embed(monkeypatch)
    monkeypatch.setattr("app.api.v1.kb.schedule_processing", lambda doc_id, resume=False: None)
    monkeypatch.setattr(pipeline, "download_file", lambda *a, **k: None)
    monkeypatch.setattr(pipeline, "parse_document", lambda *a, **k: [
        {"content": "新原文第一段", "meta": {}}, {"content": "新原文第二段", "meta": {}}])
    kb_id = _create_kb(client, auth_headers, embedding_model)
    try:
        doc = _add_doc(kb_id)
        _add_chunk(doc, "旧解析片", meta={"index": 0})
        manual = _add_chunk(doc, MANUAL, source="manual")

        res = client.post(f"{KB}/{kb_id}/documents/{doc.id}/reprocess", headers=auth_headers)
        assert res.status_code == 200, res.text
        assert _chunk_row(manual) is not None, "重新解析不能删人工切片"
        db = SessionLocal()
        try:
            assert db.query(DocumentChunk).filter(DocumentChunk.doc_id == doc.id, DocumentChunk.source == "parsed").count() == 0
        finally:
            db.close()

        pipeline.process_document(doc.id)
        db = SessionLocal()
        try:
            parsed = db.query(DocumentChunk).filter(DocumentChunk.doc_id == doc.id, DocumentChunk.source == "parsed").all()
            assert len(parsed) == 2, "解析切片按新原文重建"
            assert db.get(DocumentChunk, manual) is not None
            row = db.get(Document, doc.id)
            assert row.status == "ready" and row.chunk_count == 2, "chunk_count 只算解析产物"
        finally:
            db.close()
    finally:
        client.delete(f"{KB}/{kb_id}", headers=auth_headers)


def test_reprocess_reembeds_manual_chunks_with_current_model(client, auth_headers, embedding_model, monkeypatch):
    """重新解析时人工切片按库当前的向量模型重算。

    人工切片要保留（D-29），但向量不跟着换的话，换过向量模型后它们既检索不到、又永远算在"待重建"里，
    而且没有任何操作能修好。
    """
    _stub_embed(monkeypatch)
    monkeypatch.setattr("app.api.v1.kb.schedule_processing", lambda doc_id, resume=False: None)
    monkeypatch.setattr(pipeline, "download_file", lambda *a, **k: None)
    monkeypatch.setattr(pipeline, "parse_document", lambda *a, **k: [{"content": "新原文", "meta": {}}])
    kb_id = _create_kb(client, auth_headers, embedding_model)
    try:
        doc = _add_doc(kb_id)
        manual = _add_chunk(doc, MANUAL, source="manual", meta={
            "source": "manual", "embedding_mode": "model", "embedding_model": "old-model", "embedding_dim": DIM})
        assert client.post(f"{KB}/{kb_id}/documents/{doc.id}/reprocess", headers=auth_headers).status_code == 200
        pipeline.process_document(doc.id)
        row = _chunk_row(manual)
        assert row is not None and row.source == "manual"
        assert row.meta["embedding_model"] != "old-model" and row.meta["embedding_dim"] == DIM
        assert row.meta["source"] == "manual", "重算只换向量信息，meta 里的其他内容保留"
    finally:
        client.delete(f"{KB}/{kb_id}", headers=auth_headers)


def test_resume_counts_only_parsed_chunks_and_keeps_manual(client, auth_headers, embedding_model, monkeypatch):
    """续处理按 parsed 计数接着做：人工切片不参与总数核对，也不会被清掉。"""
    _stub_embed(monkeypatch)
    monkeypatch.setattr(pipeline, "download_file", lambda *a, **k: None)
    monkeypatch.setattr(pipeline, "parse_document", lambda *a, **k: [
        {"content": "第一段内容", "meta": {}}, {"content": "第二段内容", "meta": {}}])
    kb_id = _create_kb(client, auth_headers, embedding_model)
    try:
        doc = _add_doc(kb_id, status="failed")
        _add_chunk(doc, "已入库的第一段", meta={"index": 0})
        manual = _add_chunk(doc, MANUAL, source="manual")
        db = SessionLocal()
        try:
            row = db.get(Document, doc.id)
            row.chunk_total = 2
            db.commit()
        finally:
            db.close()

        pipeline.process_document(doc.id, resume=True)
        db = SessionLocal()
        try:
            parsed = db.query(DocumentChunk).filter(DocumentChunk.doc_id == doc.id, DocumentChunk.source == "parsed").all()
            assert len(parsed) == 2, "从已入库的第 1 片接着做，总数 2"
            assert db.get(DocumentChunk, manual) is not None, "续处理不能删人工切片"
        finally:
            db.close()
    finally:
        client.delete(f"{KB}/{kb_id}", headers=auth_headers)


def test_chunk_management_requires_admin_or_developer(client, caller_headers, embedding_model):
    """caller 调切片管理接口 403（与知识库其他管理接口同一个 require_roles）。"""
    assert client.get(f"{KB}/1/documents/1/chunks", headers=caller_headers).status_code == 403
    assert client.post(f"{KB}/1/documents/1/chunks", headers=caller_headers, json={"content": "x"}).status_code == 403


def test_chunk_management_rejects_api_key(client, auth_headers, embedding_model):
    """API Key 不能访问管理接口 403。"""
    kb_id = _create_kb(client, auth_headers, embedding_model)
    try:
        key = client.post("/api/v1/api-keys", headers=auth_headers,
                          json={"name": "pytest-chunk-key-" + _uid(), "quota": 5, "kb_ids": [kb_id]})
        assert key.status_code == 200, key.text
        try:
            res = client.get(f"{KB}/{kb_id}/documents/1/chunks", headers={"Authorization": f"Bearer {key.json()['key']}"})
            assert res.status_code == 403, res.text
        finally:
            client.delete(f"/api/v1/api-keys/{key.json()['id']}", headers=auth_headers)
    finally:
        client.delete(f"{KB}/{kb_id}", headers=auth_headers)


def test_hidden_kb_is_404_for_developer(client, auth_headers, developer_headers, embedding_model):
    """看不到的知识库：切片接口一律 404「知识库不存在」，不暴露库与文档是否存在。"""
    kb_id = _create_kb(client, auth_headers, embedding_model, is_public=False, visible_roles=["admin"])
    try:
        doc = _add_doc(kb_id)
        _add_chunk(doc, MANUAL)
        res = client.get(f"{KB}/{kb_id}/documents/{doc.id}/chunks", headers=developer_headers)
        assert res.status_code == 404 and res.json()["detail"] == "知识库不存在"
        res = client.get(f"{KB}/{kb_id}/documents/{doc.id}", headers=developer_headers)
        assert res.status_code == 404 and res.json()["detail"] == "知识库不存在"
    finally:
        client.delete(f"{KB}/{kb_id}", headers=auth_headers)
