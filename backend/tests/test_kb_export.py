"""知识库导出（docs/15 KB-16）：把一个库的全部切片导出成 CSV / JSONL。

为什么单独一个文件：这里的失败大多不会抛异常，只会"悄悄给出一份不对的文件"——
- 不带 BOM 时 Excel 打开中文乱码，用户以为内容坏了；
- 转义少一步（引号、逗号、换行、公式注入）时表格串列，或 Excel 把内容当公式执行；
- 序号排错时同一篇文档的切片顺序乱了，用户根本看不出那是第几片；
- 看不到的库没 404 时，导出的内容就是别人不该看的库。

所以这里逐项断言：列头、行数、BOM、转义、序号、鉴权（404 / 403）、审计。
切片直接用 ORM 插入（不连 MinIO、不连向量服务），参照 test_kb.py 里造切片的方式。
"""
from __future__ import annotations

import csv
import io
import json
import re
import uuid

import pytest

from app.db.models import Document, DocumentChunk, User
from app.db.session import SessionLocal

KB = "/api/v1/knowledge-bases"

# 三种内容各一行：普通文本、带逗号 / 引号 / 换行的内容、以 = 开头的公式注入内容
PLAIN = "智枢请假流程：员工提交申请后由直属主管审批"
TRICKY = '第一行,含逗号"含引号"\n第二行'
FORMULA = "=SUM(1,2)"


def _uid() -> str:
    return uuid.uuid4().hex[:6]


def _create_kb(client, auth_headers, *, name: str, is_public: bool = True, visible_roles: list | None = None,
               embedding_model: dict | None = None) -> int:
    """建一个知识库（绑一个一次性向量模型）。不传 embedding_model 时现建一个，用完由 cleanup 回收。"""
    if embedding_model is None:
        model = client.post("/api/v1/embedding-models", headers=auth_headers, json={
            "name": "pytest-kb-export-embed-" + _uid(), "provider": "openai",
            "api_base": "https://pytest.invalid/v1", "api_key": "pytest-key",
            "model_name": "pytest-embed-model", "dim": 768,
        })
        assert model.status_code == 200, model.text
        model_id = model.json()["id"]
    else:
        model_id = embedding_model["id"]
    created = client.post(KB, headers=auth_headers, json={
        "name": name, "embedding_model_id": model_id, "chunk_size": 200, "chunk_overlap": 0,
        "is_public": is_public, "visible_roles": visible_roles or [],
    })
    assert created.status_code == 200, created.text
    return created.json()["id"]


def _add_chunks(client, auth_headers, kb_id: int, chunks: list[tuple[str, str]]) -> list[int]:
    """插一篇文档与若干切片：切片直接用 ORM 写入（不走 MinIO 与解析）。

    每项是 (文件名, 内容)。切片的 meta 里带 index（入库时记的切片序号）与一个自定义键，
    用来验证 meta 原样导出。向量列不填 —— 导出与检索都跟它无关。
    """
    db = SessionLocal()
    try:
        doc = Document(kb_id=kb_id, name="pytest-export.txt", file_path="pytest/unused.txt",
                       file_type="txt", status="ready")
        db.add(doc)
        db.flush()
        ids = []
        for index, (_, content) in enumerate(chunks):
            chunk = DocumentChunk(doc_id=doc.id, kb_id=kb_id, content=content,
                                  meta={"index": index, "embedding_mode": "model"}, token_count=len(content))
            db.add(chunk)
            db.flush()
            ids.append(chunk.id)
        db.commit()
        return ids
    finally:
        db.close()


def _csv_rows(content: bytes) -> list[list[str]]:
    """解析导出的 CSV（去 BOM 后按标准 CSV 规则读，能正确还原转义）。"""
    return list(csv.reader(io.StringIO(content.decode("utf-8-sig"))))


def _export(client, headers, kb_id: int, params: dict | None = None):
    return client.get(f"{KB}/{kb_id}/export", headers=headers, params=params or {})


@pytest.fixture
def developer_headers(client, auth_headers):
    """developer 账号的登录头（用例结束删掉账号）。"""
    username = "pytest-kb-export-dev-" + _uid()
    created = client.post("/api/v1/users", headers=auth_headers, json={"username": username, "password": "dev12345", "role": "developer"})
    assert created.status_code == 200, created.text
    token = client.post("/api/v1/auth/login", json={"username": username, "password": "dev12345"}).json()["token"]
    yield {"Authorization": "Bearer " + token}
    client.delete(f"/api/v1/users/{created.json()['id']}", headers=auth_headers)


# --------------------------------------------------------------- 1. CSV 内容与转义

def test_export_csv_headers_rows_bom_and_filename(client, auth_headers, embedding_model):
    """列头、行数、BOM、文件名四样都要对：BOM 缺了 Excel 打开中文乱码，文件名乱码用户也不知道这是什么。"""
    kb_id = _create_kb(client, auth_headers, name="pytest-kb-export-" + _uid(), embedding_model=embedding_model)
    try:
        _add_chunks(client, auth_headers, kb_id, [("a.txt", PLAIN), ("a.txt", "第二片")])

        res = _export(client, auth_headers, kb_id)
        assert res.status_code == 200, res.text
        assert res.content.startswith(b"\xef\xbb\xbf"), "CSV 必须带 UTF-8 BOM，否则 Excel 打开中文乱码"
        assert res.headers["content-type"].startswith("text/csv; charset=utf-8")
        disposition = res.headers["content-disposition"]
        assert disposition.startswith("attachment;"), disposition
        assert re.search(rf'filename="kb-{kb_id}-\d{{8}}\.csv"', disposition), disposition

        rows = _csv_rows(res.content)
        assert rows[0] == ["doc_id", "doc_name", "chunk_index", "content", "meta", "启用", "来源"]
        assert len(rows) == 3, "表头 + 2 行"
        assert [r[2] for r in rows[1:]] == ["0", "1"], "切片序号要按入库时记的 meta.index 排"
        assert rows[1][3] == PLAIN
        assert [r[5] for r in rows[1:]] == ["true", "true"], "启停用稳定代码 true / false"
        assert [r[6] for r in rows[1:]] == ["parsed", "parsed"], "来源用稳定代码 parsed / manual"
    finally:
        client.delete(f"{KB}/{kb_id}", headers=auth_headers)


def test_export_csv_escapes_quotes_commas_newlines_and_formulas(client, auth_headers, embedding_model):
    """含逗号 / 引号 / 换行的内容要按 CSV 规则转义；以 = 开头的要加单引号防公式注入。"""
    kb_id = _create_kb(client, auth_headers, name="pytest-kb-export-" + _uid(), embedding_model=embedding_model)
    try:
        _add_chunks(client, auth_headers, kb_id, [("a.txt", TRICKY), ("a.txt", FORMULA)])

        res = _export(client, auth_headers, kb_id)
        assert res.status_code == 200, res.text
        rows = _csv_rows(res.content)
        assert rows[1][3] == TRICKY, "带逗号 / 引号 / 换行的内容要能原样还原"
        assert rows[2][3] == "'" + FORMULA, "以 = 开头的单元格前面要加单引号，否则 Excel 当公式执行"
        # meta 在 CSV 里是 JSON 字符串
        assert json.loads(rows[1][4]) == {"index": 0, "embedding_mode": "model"}
    finally:
        client.delete(f"{KB}/{kb_id}", headers=auth_headers)


def test_export_csv_orders_by_doc_then_chunk_index(client, auth_headers, embedding_model):
    """按 (doc_id, 切片序号) 升序：先按文档（doc_id 升序），同一篇文档内按切片序号递增，不能串。"""
    kb_id = _create_kb(client, auth_headers, name="pytest-kb-export-" + _uid(), embedding_model=embedding_model)
    db = SessionLocal()
    try:
        doc_ids = {}
        for doc_name in ("b.txt", "a.txt"):
            doc = Document(kb_id=kb_id, name=doc_name, file_path="pytest/unused.txt", file_type="txt", status="ready")
            db.add(doc)
            db.flush()
            doc_ids[doc_name] = doc.id
            for index in (2, 0, 1):  # 故意乱序插入，导出必须按序号排
                db.add(DocumentChunk(doc_id=doc.id, kb_id=kb_id, content=f"{doc_name}-{index}",
                                     meta={"index": index}, token_count=1))
        db.commit()
        # 文档按 doc_id 升序（b.txt 先建、doc_id 小），文档内按切片序号升序
        expected = [(str(doc_ids["b.txt"]), "0"), (str(doc_ids["b.txt"]), "1"), (str(doc_ids["b.txt"]), "2"),
                    (str(doc_ids["a.txt"]), "0"), (str(doc_ids["a.txt"]), "1"), (str(doc_ids["a.txt"]), "2")]

        res = _export(client, auth_headers, kb_id)
        assert res.status_code == 200, res.text
        rows = _csv_rows(res.content)[1:]
        assert [(r[0], r[2]) for r in rows] == expected
        assert [r[1] for r in rows] == ["b.txt"] * 3 + ["a.txt"] * 3, "doc_name 要与 doc_id 对得上"
    finally:
        db.close()
        client.delete(f"{KB}/{kb_id}", headers=auth_headers)


# --------------------------------------------------------------- 2. JSONL

def test_export_jsonl_one_object_per_line_with_meta_object(client, auth_headers, embedding_model):
    """JSONL：每行能被 json.loads 解析，meta 是对象（不是 CSV 里的字符串），中文不转义。"""
    kb_id = _create_kb(client, auth_headers, name="pytest-kb-export-" + _uid(), embedding_model=embedding_model)
    try:
        _add_chunks(client, auth_headers, kb_id, [("a.txt", PLAIN), ("a.txt", TRICKY)])

        res = _export(client, auth_headers, kb_id, {"format": "jsonl"})
        assert res.status_code == 200, res.text
        assert res.headers["content-type"].startswith("application/x-ndjson; charset=utf-8")
        disposition = res.headers["content-disposition"]
        assert re.search(rf'filename="kb-{kb_id}-\d{{8}}\.jsonl"', disposition), disposition

        text = res.content.decode("utf-8")
        lines = [line for line in text.split("\n") if line]
        assert len(lines) == 2
        assert PLAIN in text, "ensure_ascii=False：中文原样可读"
        for line, expected_index in zip(lines, (0, 1)):
            row = json.loads(line)
            assert row["chunk_index"] == expected_index
            assert row["meta"] == {"index": expected_index, "embedding_mode": "model"}, "meta 必须是对象"
            assert isinstance(row["meta"], dict)
            assert row["is_enabled"] is True, "启停导出布尔值"
            assert row["source"] == "parsed", "来源导出稳定代码"
            assert set(row) == {"doc_id", "doc_name", "chunk_index", "content", "meta", "is_enabled", "source"}
    finally:
        client.delete(f"{KB}/{kb_id}", headers=auth_headers)


# --------------------------------------------------------------- 3. 参数与鉴权

def test_export_rejects_unknown_format(client, auth_headers, embedding_model):
    """format 只接受 csv / jsonl，其余值 422：格式不对还静默给 CSV，用户拿到的是错的文件。"""
    kb_id = _create_kb(client, auth_headers, name="pytest-kb-export-" + _uid(), embedding_model=embedding_model)
    try:
        res = _export(client, auth_headers, kb_id, {"format": "xml"})
        assert res.status_code == 422, res.text
    finally:
        client.delete(f"{KB}/{kb_id}", headers=auth_headers)


def test_export_service_rejects_unknown_format(client, auth_headers, embedding_model):
    """服务层也挡一道：绕过路由直接调服务时不能拿到一份格式不对的文件（服务端是校验的唯一权威）。"""
    from app.core.exceptions import BizError
    from app.services import kb_service

    kb_id = _create_kb(client, auth_headers, name="pytest-kb-export-" + _uid(), embedding_model=embedding_model)
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.username == "admin").first()
        with pytest.raises(BizError) as err:
            kb_service.export_kb(db, kb_id, user, "xml")
        assert err.value.status_code == 422
    finally:
        db.close()
        client.delete(f"{KB}/{kb_id}", headers=auth_headers)


def test_export_defaults_to_csv(client, auth_headers, embedding_model):
    """不传 format 时默认 csv。"""
    kb_id = _create_kb(client, auth_headers, name="pytest-kb-export-" + _uid(), embedding_model=embedding_model)
    try:
        _add_chunks(client, auth_headers, kb_id, [("a.txt", PLAIN)])
        res = _export(client, auth_headers, kb_id)
        assert res.status_code == 200, res.text
        assert res.content.startswith(b"\xef\xbb\xbf")
        assert res.headers["content-type"].startswith("text/csv; charset=utf-8")
    finally:
        client.delete(f"{KB}/{kb_id}", headers=auth_headers)


def test_export_hidden_kb_is_404_for_developer(client, auth_headers, developer_headers, embedding_model):
    """developer 导出"仅管理员可见"的库 404：与本文件其它接口同一口径，不暴露库是否存在。"""
    kb_id = _create_kb(client, auth_headers, name="pytest-kb-export-" + _uid(),
                        is_public=False, visible_roles=["admin"], embedding_model=embedding_model)
    try:
        _add_chunks(client, auth_headers, kb_id, [("a.txt", PLAIN)])
        res = _export(client, developer_headers, kb_id)
        assert res.status_code == 404, res.text
        # admin 不受影响
        assert _export(client, auth_headers, kb_id).status_code == 200
    finally:
        client.delete(f"{KB}/{kb_id}", headers=auth_headers)


def test_export_requires_admin_or_developer(client, caller_headers, embedding_model):
    """caller 调导出 403（与 GET /knowledge-bases 同一个 require_roles）。"""
    res = client.get(f"{KB}/1/export", headers=caller_headers)
    assert res.status_code == 403, res.text


def test_export_rejects_api_key(client, auth_headers, embedding_model):
    """API Key 不能访问管理接口 403（require_roles 默认不放行 API Key）。"""
    kb_id = _create_kb(client, auth_headers, name="pytest-kb-export-" + _uid(), embedding_model=embedding_model)
    try:
        key = client.post("/api/v1/api-keys", headers=auth_headers, json={
            "name": "pytest-kb-export-key-" + _uid(), "quota": 5, "kb_ids": [kb_id],
        })
        assert key.status_code == 200, key.text
        raw = key.json()["key"]
        try:
            res = client.get(f"{KB}/{kb_id}/export", headers={"Authorization": f"Bearer {raw}"})
            assert res.status_code == 403, res.text
        finally:
            client.delete(f"/api/v1/api-keys/{key.json()['id']}", headers=auth_headers)
    finally:
        client.delete(f"{KB}/{kb_id}", headers=auth_headers)


def test_export_missing_kb_is_404(client, auth_headers):
    """不存在的库 404「知识库不存在」。"""
    res = _export(client, auth_headers, 99999999)
    assert res.status_code == 404, res.text


def test_export_handles_chunk_without_index(client, auth_headers, embedding_model):
    """没有 meta.index 的存量切片不能把整条查询带崩：序号留空、排在有序号的那片之后。

    切片序号是 meta 里的文本，取出来要转成整数才能排序 —— 转不动的（没有、或不是数字）
    必须当空处理，而不是让整条查询报错。
    """
    kb_id = _create_kb(client, auth_headers, name="pytest-kb-export-" + _uid(), embedding_model=embedding_model)
    db = SessionLocal()
    try:
        doc = Document(kb_id=kb_id, name="pytest-export.txt", file_path="pytest/unused.txt", file_type="txt", status="ready")
        db.add(doc)
        db.flush()
        db.add(DocumentChunk(doc_id=doc.id, kb_id=kb_id, content="有序号", meta={"index": 0}, token_count=1))
        db.add(DocumentChunk(doc_id=doc.id, kb_id=kb_id, content="没序号", meta={}, token_count=1))
        db.add(DocumentChunk(doc_id=doc.id, kb_id=kb_id, content="序号不是数字", meta={"index": "abc"}, token_count=1))
        db.commit()

        res = _export(client, auth_headers, kb_id)
        assert res.status_code == 200, res.text
        rows = _csv_rows(res.content)[1:]
        assert len(rows) == 3
        assert rows[0][2] == "0", "有序号的那片排最前"
        assert [r[2] for r in rows[1:]] == ["", ""], "取不到序号就留空，不编造"
    finally:
        db.close()
        client.delete(f"{KB}/{kb_id}", headers=auth_headers)


def test_export_includes_disabled_and_manual_chunks(client, auth_headers, embedding_model):
    """导出是全量备份：停用的切片与人工新增的切片都要在，并带上启停 / 来源两列。"""
    kb_id = _create_kb(client, auth_headers, name="pytest-kb-export-" + _uid(), embedding_model=embedding_model)
    db = SessionLocal()
    try:
        doc = Document(kb_id=kb_id, name="pytest-export.txt", file_path="pytest/unused.txt", file_type="txt", status="ready")
        db.add(doc)
        db.flush()
        db.add(DocumentChunk(doc_id=doc.id, kb_id=kb_id, content="停用的解析切片", meta={"index": 0},
                             is_enabled=False, source="parsed", token_count=1))
        db.add(DocumentChunk(doc_id=doc.id, kb_id=kb_id, content="人工新增的切片", meta={"source": "manual"},
                             is_enabled=True, source="manual", token_count=1))
        db.commit()

        res = _export(client, auth_headers, kb_id)
        assert res.status_code == 200, res.text
        rows = _csv_rows(res.content)[1:]
        assert [(r[3], r[5], r[6]) for r in rows] == [
            ("停用的解析切片", "false", "parsed"),
            ("人工新增的切片", "true", "manual"),
        ], "停用的切片也要导出，启停 / 来源用稳定代码"

        res = _export(client, auth_headers, kb_id, {"format": "jsonl"})
        lines = [json.loads(line) for line in res.content.decode("utf-8").split("\n") if line]
        assert [(line["is_enabled"], line["source"]) for line in lines] == [(False, "parsed"), (True, "manual")]
    finally:
        db.close()
        client.delete(f"{KB}/{kb_id}", headers=auth_headers)


# --------------------------------------------------------------- 4. 审计
def test_export_writes_audit(client, auth_headers, embedding_model):
    """导出写一条 export / knowledge_base 审计，detail 带格式与库名：导的是原文，没有留痕就无从追溯。"""
    name = "pytest-kb-export-" + _uid()
    kb_id = _create_kb(client, auth_headers, name=name, embedding_model=embedding_model)
    try:
        _add_chunks(client, auth_headers, kb_id, [("a.txt", PLAIN)])
        assert _export(client, auth_headers, kb_id, {"format": "jsonl"}).status_code == 200

        audits = client.get("/api/v1/audit-logs", headers=auth_headers, params={
            "resource": "knowledge_base", "resource_id": kb_id, "action": "export", "page_size": 20,
        }).json()["items"]
        mine = [a for a in audits if a["resource_id"] == kb_id]
        assert len(mine) == 1, "导出必须留一条审计"
        assert mine[0]["detail"] == {"format": "jsonl", "name": name}
    finally:
        client.delete(f"{KB}/{kb_id}", headers=auth_headers)
