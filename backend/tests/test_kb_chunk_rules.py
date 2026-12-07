"""知识库分段规则与两阶段导入（docs/15 KB-05，FR-068 / W22a）。

覆盖：
- ChunkRules 字段边界与非法值（422）；
- **默认规则逐字节复现改造前的切片**（md / docx / csv / xlsx / txt，冻结改造前的输出做对照）；
- 每条规则单独生效；
- auto_process=false 建成 pending、不排队，status=pending 筛选与知识库 pending 统计；
- 预览：≤50 片 + total + stats、不写切片不改文档、pending 与 ready 都能预览、跨库 404、解析失败 400、
  信号量占满 429；
- process：pending → uploading + 快照 + 排队、重复调用进 failed、批内独立、审计 process；
- 续处理 / 重新解析读快照（改知识库 chunk_size 后总数仍等于按快照算出的数）；
- 老上传方式快照为 NULL 且照常排队；预览 total == process 后的 chunk_total。

对象存储、向量化一律打桩；只在临时文件上跑真实解析。
"""
import json
import uuid

import pytest

from app.api.v1 import kb as kb_route
from app.config import settings
from app.db.models import Document, DocumentChunk
from app.db.session import SessionLocal
from app.rag import pipeline
from app.rag.chunk_rules import ChunkRules, build_chunks, default_chunk_rules
from app.rag.embeddings import EmbeddingResult
from app.services import kb_service, settings_service

KB = "/api/v1/knowledge-bases"

# --------------------------------------------------------------------------- 冻结的旧实现输出
#
# 改代码前用当时的 parse_document + chunk_segments 对下面的固定样例生成，chunk_size=120 / overlap=20。
# 默认规则必须与它逐字节一致（内容与 meta 都比），否则改一次代码就让存量文档的续处理总数对不上。
_BASELINE = json.loads(r"""
{"chunk_size":120,"chunk_overlap":20,"samples":{"md":[{"content":"# 第一章 总则\n总则第一段：系统用于知识库检索。","meta":{"type":"markdown","headings":{"h1":"第一章 总则"}}},{"content":"## 第一节 范围\n本节说明适用范围。","meta":{"type":"markdown","headings":{"h1":"第一章 总则","h2":"第一节 范围"}}},{"content":"### 1.1 细则\n细则内容一。细则内容二。\n#### 1.1.1 更深一层\n这一级不应单独成标题切片。","meta":{"type":"markdown","headings":{"h1":"第一章 总则","h2":"第一节 范围","h3":"1.1 细则"}}},{"content":"## 第二节 长节","meta":{"type":"markdown","headings":{"h1":"第一章 总则","h2":"第二节 长节"}}},{"content":"长节内容用于测试超长小节被通用分片器切开。长节内容用于测试超长小节被通用分片器切开。长节内容用于测试超长小节被通用分片器切开。长节内容用于测试超长小节被通用分片器切开。长节内容用于测试超长小节被通用分片器切开","meta":{"type":"markdown","headings":{"h1":"第一章 总则","h2":"第二节 长节"}}},{"content":"。长节内容用于测试超长小节被通用分片器切开。长节内容用于测试超长小节被通用分片器切开。长节内容用于测试超长小节被通用分片器切开。","meta":{"type":"markdown","headings":{"h1":"第一章 总则","h2":"第二节 长节"}}}],"txt":[{"content":"第一段内容较短。\n\n第二段有一些内容，需要保持段落结构。\n第三段继续写一些文字让这一节超过切片长度。补充说明。补充说明。补充说明。补充说明。补充说明。补充说明。补充说明。补充说明。补充说明。补充说明。补充说明。补充说明。\n\n第四段结尾。","meta":{"type":"text"}}],"csv":[{"content":"标题: 阿司匹林 | 规格: 100mg | 说明: 解热镇痛","meta":{"type":"table","row":2}},{"content":"标题: 紫杉醇注射液 | 规格: 30mg","meta":{"type":"table","row":3,"part":1}},{"content":"标题: 紫杉醇注射液 | 说明: 适应症描述内容。适应症描述内容。适应症描述内容。适应症描述内容。适应症描述内容。适应症描述内容。适应症描述内容。适应症描述内容。适应症描述内容。适应症描述内容。适应症描述内容。适应症描述内容。","meta":{"type":"table","row":3,"part":2}},{"content":"标题: 维生素C | 规格: 100mg | 说明: 补充维生素","meta":{"type":"table","row":4}}],"docx":[{"content":"第一章 总则","meta":{"type":"docx","heading":"第一章 总则","style":"Heading 1"}},{"content":"正文第一段。","meta":{"type":"docx","heading":"第一章 总则","style":"Normal"}},{"content":"正文第二段，同属第一章。","meta":{"type":"docx","heading":"第一章 总则","style":"Normal"}},{"content":"第二章 表格","meta":{"type":"docx","heading":"第二章 表格","style":"Heading 1"}},{"content":"项目: 身高 | 数值: 180","meta":{"type":"docx","heading":"第二章 表格","style":"Table","table":1,"row":2}}],"xlsx":[{"content":"标题: 阿司匹林 | 规格: 100mg | 说明: 解热镇痛","meta":{"type":"table","row":2,"sheet":"药品"}},{"content":"标题: 紫杉醇注射液 | 规格: 30mg","meta":{"type":"table","row":3,"sheet":"药品","part":1}},{"content":"标题: 紫杉醇注射液 | 说明: 适应症描述内容。适应症描述内容。适应症描述内容。适应症描述内容。适应症描述内容。适应症描述内容。适应症描述内容。适应症描述内容。适应症描述内容。适应症描述内容。适应症描述内容。适应症描述内容。","meta":{"type":"table","row":3,"sheet":"药品","part":2}},{"content":"名称: 阿司匹林 | 数量: 10","meta":{"type":"table","row":2,"sheet":"库存"}}]}}
""")

_SAMPLE_MD = """# 第一章 总则
总则第一段：系统用于知识库检索。

## 第一节 范围
本节说明适用范围。

### 1.1 细则
细则内容一。细则内容二。
#### 1.1.1 更深一层
这一级不应单独成标题切片。

## 第二节 长节
""" + "长节内容用于测试超长小节被通用分片器切开。" * 8 + "\n"

_SAMPLE_TXT = ("第一段内容较短。\n\n"
               "第二段有一些内容，需要保持段落结构。\n"
               "第三段继续写一些文字让这一节超过切片长度。" + "补充说明。" * 12 + "\n\n"
               "第四段结尾。\n")

_SAMPLE_CSV = ("标题,规格,说明\n"
               "阿司匹林,100mg,解热镇痛\n"
               "紫杉醇注射液,30mg," + "适应症描述内容。" * 12 + "\n"
               "维生素C,100mg,补充维生素\n")


def _uid() -> str:
    return uuid.uuid4().hex[:6]


def _make_docx(path) -> None:
    docx = pytest.importorskip("docx")
    d = docx.Document()
    d.add_paragraph("第一章 总则", style="Heading 1")
    d.add_paragraph("正文第一段。")
    d.add_paragraph("正文第二段，同属第一章。")
    d.add_paragraph("第二章 表格", style="Heading 1")
    t = d.add_table(rows=2, cols=2)
    t.rows[0].cells[0].text = "项目"
    t.rows[0].cells[1].text = "数值"
    t.rows[1].cells[0].text = "身高"
    t.rows[1].cells[1].text = "180"
    d.save(str(path))


def _make_xlsx(path) -> None:
    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "药品"
    ws.append(["标题", "规格", "说明"])
    ws.append(["阿司匹林", "100mg", "解热镇痛"])
    ws.append(["紫杉醇注射液", "30mg", "适应症描述内容。" * 12])
    wb.create_sheet("空表")
    ws3 = wb.create_sheet("库存")
    ws3.append(["名称", "数量"])
    ws3.append(["阿司匹林", 10])
    wb.save(str(path))


def _write_samples(tmp_path) -> dict:
    """与冻结 baseline 时完全相同的五个样例文件。"""
    paths = {}
    for ext, text in (("md", _SAMPLE_MD), ("txt", _SAMPLE_TXT), ("csv", _SAMPLE_CSV)):
        p = tmp_path / f"source.{ext}"
        p.write_text(text, encoding="utf-8")
        paths[ext] = p
    paths["docx"] = tmp_path / "source.docx"
    _make_docx(paths["docx"])
    paths["xlsx"] = tmp_path / "source.xlsx"
    _make_xlsx(paths["xlsx"])
    return paths


# --------------------------------------------------------------------------- 公共夹具


@pytest.fixture
def kb(client, auth_headers, embedding_model):
    r = client.post(f"{KB}", headers=auth_headers, json={
        "name": "pytest-chunk-rules-" + _uid(), "embedding_model_id": embedding_model["id"],
        "chunk_size": 200, "chunk_overlap": 20,
    })
    assert r.status_code == 200, r.text
    yield r.json()
    client.delete(f"{KB}/{r.json()['id']}", headers=auth_headers)


@pytest.fixture
def blobstore(monkeypatch):
    """对象存储与排队打桩：上传只记下字节，下载按对象名写回临时文件，后台处理不真跑。"""
    store: dict = {}
    scheduled: list = []

    def _upload(name, path, size, ctype):
        with open(path, "rb") as f:
            store[name] = f.read()

    def _download(name, local):
        with open(local, "wb") as f:
            f.write(store[name])

    monkeypatch.setattr(kb_service, "upload_path", _upload)
    monkeypatch.setattr(kb_service, "download_file", _download)
    monkeypatch.setattr(kb_service, "stat_object", lambda name: {"size": len(store[name])} if name in store else None)
    monkeypatch.setattr(kb_route, "schedule_processing", lambda doc_id, resume=False: scheduled.append(doc_id))
    return {"store": store, "scheduled": scheduled}


def _serve_pipeline(monkeypatch, blobstore) -> None:
    """后台处理也读同一个打桩存储（解析用真实实现）。"""
    def _download(remote, local):
        with open(local, "wb") as f:
            f.write(blobstore["store"][remote])

    monkeypatch.setattr(pipeline, "download_file", _download)


@pytest.fixture
def ingest_opts(monkeypatch):
    def _set(batch_size=10, embed_concurrency=1, write_buffer=0, embedding_request_size=20):
        opts = settings_service.IngestOptions(
            batch_size=batch_size, embed_concurrency=embed_concurrency,
            write_buffer=write_buffer, embedding_request_size=embedding_request_size)
        monkeypatch.setattr(settings_service, "ingest_options", lambda db: opts)
        return opts

    return _set


def _embed_stub(calls: list, fail_at: int | None = None):
    def _embed(texts, request_size=None, spec=None):
        calls.append(len(texts))
        if fail_at is not None and len(calls) == fail_at:
            raise RuntimeError("向量服务断了")
        return EmbeddingResult([[0.0] * settings.EMBEDDING_DIM for _ in texts], "model", "pytest-embed",
                               settings.EMBEDDING_DIM)

    return _embed


def _upload(client, headers, kb_id: int, filename: str, data: bytes = b"hello", auto_process: bool = True):
    params = {} if auto_process else {"auto_process": "false"}
    return client.post(f"{KB}/{kb_id}/documents", headers=headers, params=params,
                       files={"file": (filename, data, "application/octet-stream")})


def _doc_fields(doc_id: int, *fields):
    db = SessionLocal()
    try:
        doc = db.get(Document, doc_id)
        if doc is None:
            return {name: None for name in fields}
        return {name: getattr(doc, name) for name in fields}
    finally:
        db.close()


def _chunk_count(doc_id: int) -> int:
    db = SessionLocal()
    try:
        return db.query(DocumentChunk).filter(DocumentChunk.doc_id == doc_id).count()
    finally:
        db.close()


def _audits(client, headers, resource_id: int, action: str) -> list:
    r = client.get("/api/v1/audit-logs", headers=headers,
                   params={"resource": "document", "resource_id": resource_id, "action": action, "page_size": 20})
    assert r.status_code == 200, r.text
    return r.json()["items"]


def _preview(client, headers, kb_id: int, doc_id: int, rules: dict):
    return client.post(f"{KB}/{kb_id}/documents/{doc_id}/preview", headers=headers, json={"chunk_rules": rules})


# --------------------------------------------------------------------------- ChunkRules 校验（422）

_VALID_BOUNDARIES = [
    {},
    {"chunk_size": 50, "chunk_overlap": 0},
    {"chunk_size": 5000, "chunk_overlap": 1000},
    {"separators": ["\n"]},
    {"separators": ["x" * 10] * 1 + [str(i) for i in range(11)]},  # 12 项，每项都在 1～10 字
    {"markdown_heading_levels": 1},
    {"markdown_heading_levels": 6},
    {"table_header_row": 1},
    {"table_header_row": 50},
    {"table_sheets": []},  # 空列表 = 全部工作表
    {"table_sheets": [f"表{i}" for i in range(50)]},
    {"table_key_column": "x"},
    {"table_key_column": "字" * 100},
]


@pytest.mark.parametrize("rules", _VALID_BOUNDARIES)
def test_chunk_rules_accepts_boundaries(client, auth_headers, rules):
    """边界值能过校验：文档不存在，因此在通过校验之后才 404（不是 422）。"""
    r = _preview(client, auth_headers, 999999, 999999, rules)
    assert r.status_code == 404, r.text


_INVALID_RULES = [
    {"chunk_size": 49},
    {"chunk_size": 5001},
    {"chunk_size": "abc"},
    {"chunk_overlap": -1},
    {"chunk_overlap": 1001},
    {"chunk_size": 500, "chunk_overlap": 500},  # overlap 等于 size
    {"chunk_size": 500, "chunk_overlap": 600},  # overlap 大于 size
    {"separators": []},
    {"separators": [""]},
    {"separators": ["。", "。"]},  # 重复
    {"separators": ["字" * 11]},  # 单项超长
    {"separators": [str(i) for i in range(13)]},  # 超过 12 项
    {"markdown_heading_levels": 0},
    {"markdown_heading_levels": 7},
    {"table_header_row": 0},
    {"table_header_row": 51},
    {"table_sheets": [""]},
    {"table_sheets": ["字" * 101]},
    {"table_sheets": [f"表{i}" for i in range(51)]},
    {"table_key_column": ""},
    {"table_key_column": "字" * 101},
    {"unknown_field": 1},  # 多余字段
]


@pytest.mark.parametrize("rules", _INVALID_RULES)
def test_chunk_rules_rejects_invalid_values(client, auth_headers, rules):
    assert _preview(client, auth_headers, 999999, 999999, rules).status_code == 422


def test_preview_body_rejects_extra_top_level_fields(client, auth_headers):
    r = client.post(f"{KB}/999999/documents/999999/preview", headers=auth_headers,
                    json={"chunk_rules": {}, "extra": 1})
    assert r.status_code == 422


def test_process_body_limits_and_requires_rules(client, auth_headers, kb):
    """doc_ids 1～100、去重口径来自 BatchIn；chunk_rules 必填，多余字段 422。"""
    url = f"{KB}/{kb['id']}/documents/process"
    assert client.post(url, headers=auth_headers, json={"doc_ids": [], "chunk_rules": {}}).status_code == 422
    assert client.post(url, headers=auth_headers, json={"doc_ids": list(range(1, 102)), "chunk_rules": {}}).status_code == 422
    assert client.post(url, headers=auth_headers, json={"doc_ids": [1]}).status_code == 422
    assert client.post(url, headers=auth_headers, json={"doc_ids": [1], "chunk_rules": {}, "x": 1}).status_code == 422


# --------------------------------------------------------------------------- 默认规则逐字节一致


@pytest.mark.parametrize("ext", ["md", "txt", "csv", "docx", "xlsx"])
def test_default_rules_match_legacy_output_byte_for_byte(ext, tmp_path):
    """默认规则切出来的每一片，内容与 meta 都必须与改造前完全一致。"""
    paths = _write_samples(tmp_path)
    chunks = build_chunks(str(paths[ext]), ext,
                          default_chunk_rules(_BASELINE["chunk_size"], _BASELINE["chunk_overlap"]))
    assert chunks == _BASELINE["samples"][ext]


def test_legacy_entry_points_still_match_with_explicit_none(tmp_path):
    """不传 rules 的老调用（pipeline.chunk_segments / split_table_row）行为不变。"""
    paths = _write_samples(tmp_path)
    from app.rag import parser

    segments = parser.parse_document(str(paths["csv"]), "csv")
    assert pipeline.chunk_segments(segments, "csv", 120, 20) == _BASELINE["samples"]["csv"]


# --------------------------------------------------------------------------- 每条规则单独生效


def test_custom_separators_split_where_configured(tmp_path):
    p = tmp_path / "s.txt"
    p.write_text("第一段" + "甲" * 30 + "。\n\n第二段" + "乙" * 30 + "。\n\n第三段" + "丙" * 30 + "。", encoding="utf-8")
    rules = ChunkRules(chunk_size=60, chunk_overlap=0, separators=["\n\n"])
    assert [c["content"] for c in build_chunks(str(p), "txt", rules)] == [
        "第一段" + "甲" * 30 + "。",
        "第二段" + "乙" * 30 + "。",
        "第三段" + "丙" * 30 + "。",
    ]


def test_normalize_whitespace_collapses_runs_and_keeps_paragraphs(tmp_path):
    from app.rag.chunk_rules import clean_text

    rules = ChunkRules(chunk_size=120, chunk_overlap=0, normalize_whitespace=True)
    raw = "第一行  多空格\t制表\u3000全角  \n\n\n\n第二段  \n\n第三段"
    assert clean_text(raw, rules) == "第一行 多空格 制表 全角\n\n第二段\n\n第三段"
    p = tmp_path / "n.txt"
    p.write_text(raw, encoding="utf-8")
    assert [c["content"] for c in build_chunks(str(p), "txt", rules)] == ["第一行 多空格 制表 全角\n\n第二段\n\n第三段"]


def test_remove_urls_and_emails(tmp_path):
    p = tmp_path / "u.txt"
    p.write_text("见 https://example.com/a?b=1 或 admin@example.com 联系", encoding="utf-8")
    rules = ChunkRules(chunk_size=120, chunk_overlap=0, remove_urls_emails=True)
    assert [c["content"] for c in build_chunks(str(p), "txt", rules)] == ["见  或  联系"]


def test_markdown_heading_levels_control_split_depth(tmp_path):
    paths = _write_samples(tmp_path)
    base = default_chunk_rules(120, 20)
    shallow = [c for c in build_chunks(str(paths["md"]), "md", base.model_copy(update={"markdown_heading_levels": 1}))]
    assert all(set(c["meta"]["headings"]) <= {"h1"} for c in shallow)
    assert any("#### 1.1.1" in c["content"] for c in shallow)  # h4 不切，落在 h1 片里

    deep = build_chunks(str(paths["md"]), "md", base.model_copy(update={"markdown_heading_levels": 4}))
    assert any(c["content"].startswith("#### 1.1.1 更深一层") for c in deep)
    assert any(c["meta"]["headings"].get("h4") == "1.1.1 更深一层" for c in deep)


def test_docx_merge_short_paragraphs_merges_same_heading_but_not_table_rows(tmp_path):
    p = tmp_path / "m.docx"
    _make_docx(p)
    rules = default_chunk_rules(120, 20).model_copy(update={"docx_merge_short_paragraphs": True})
    chunks = build_chunks(str(p), "docx", rules)
    assert [c["content"] for c in chunks] == [
        "第一章 总则\n正文第一段。\n正文第二段，同属第一章。",
        "第二章 表格",
        "项目: 身高 | 数值: 180",
    ]
    # 合并片的 meta 取第一段（Normal），表格行仍是自己的 style / row
    assert chunks[0]["meta"] == {"type": "docx", "heading": "第一章 总则", "style": "Heading 1"}
    assert chunks[2]["meta"]["style"] == "Table" and chunks[2]["meta"]["row"] == 2
    # 不开启时不合并（与默认一致）
    assert len(build_chunks(str(p), "docx", default_chunk_rules(120, 20))) == 5


def test_table_header_row_uses_real_row_numbers(tmp_path):
    p = tmp_path / "h.csv"
    p.write_text("元信息行\n标题,规格\n阿司匹林,100mg\n", encoding="utf-8")
    rules = default_chunk_rules(120, 0).model_copy(update={"table_header_row": 2})
    assert build_chunks(str(p), "csv", rules) == [
        {"content": "标题: 阿司匹林 | 规格: 100mg", "meta": {"type": "table", "row": 3}},
    ]


def test_table_sheets_filter_and_missing_sheet_warning(tmp_path):
    p = tmp_path / "w.xlsx"
    _make_xlsx(p)
    warnings: list = []
    rules = default_chunk_rules(120, 0).model_copy(update={"table_sheets": ["库存", "不存在"]})
    chunks = build_chunks(str(p), "xlsx", rules, warnings=warnings)
    assert [c["meta"]["sheet"] for c in chunks] == ["库存"]
    assert chunks[0]["content"] == "名称: 阿司匹林 | 数量: 10"
    assert warnings == ["工作表「不存在」不在工作簿中，已跳过"]


def test_table_key_column_moves_identifier_to_front(tmp_path):
    p = tmp_path / "k.csv"
    p.write_text("规格,标题,说明\n30mg,紫杉醇注射液," + "适应症。" * 20 + "\n100mg,阿司匹林,解热镇痛\n", encoding="utf-8")
    rules = default_chunk_rules(80, 10).model_copy(update={"table_key_column": "标题"})
    chunks = build_chunks(str(p), "csv", rules)
    assert len(chunks) >= 3
    assert all(c["content"].startswith("标题: 紫杉醇注射液") for c in chunks[:3])  # 超长行每片都以它开头
    assert chunks[-1]["content"] == "标题: 阿司匹林 | 规格: 100mg | 说明: 解热镇痛"  # 不切的整行也挪到最前


def test_table_key_column_missing_from_header_is_reported(tmp_path):
    p = tmp_path / "k2.csv"
    p.write_text("规格,标题\n30mg,紫杉醇注射液\n", encoding="utf-8")
    rules = default_chunk_rules(120, 0).model_copy(update={"table_key_column": "不存在"})
    warnings: list = []
    chunks = build_chunks(str(p), "csv", rules, warnings=warnings)
    assert warnings == ["行标识列「不存在」不在表头中，已按首列处理"]
    assert chunks[0]["content"].startswith("规格: 30mg")


# --------------------------------------------------------------------------- 上传 → pending


def test_upload_without_auto_process_creates_pending_and_does_not_queue(client, auth_headers, kb, blobstore):
    r = _upload(client, auth_headers, kb["id"], "pytest-pending.txt", b"hello world", auto_process=False)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "pending"  # 返回体形状不变
    doc_id = r.json()["id"]
    assert blobstore["scheduled"] == []  # 不排队
    assert _doc_fields(doc_id, "status", "chunk_rules", "processing_node", "chunk_count") == {
        "status": "pending", "chunk_rules": None, "processing_node": None, "chunk_count": 0,
    }
    assert [a["detail"] for a in _audits(client, auth_headers, doc_id, "upload")] == [
        {"kb_id": kb["id"], "name": "pytest-pending.txt"},
    ]


def test_upload_default_still_queues_immediately(client, auth_headers, kb, blobstore):
    r = _upload(client, auth_headers, kb["id"], "pytest-legacy.txt", b"hello")
    assert r.status_code == 200, r.text
    doc_id = r.json()["id"]
    assert r.json()["status"] == "uploading"
    assert blobstore["scheduled"] == [doc_id]
    assert _doc_fields(doc_id, "chunk_rules", "processing_node") == {
        "chunk_rules": None, "processing_node": pipeline.NODE_NAME,
    }


def test_pending_status_filter_and_kb_stats(client, auth_headers, kb, blobstore):
    p1 = _upload(client, auth_headers, kb["id"], "pytest-p1.txt", b"a", auto_process=False).json()
    p2 = _upload(client, auth_headers, kb["id"], "pytest-p2.txt", b"b", auto_process=False).json()
    _upload(client, auth_headers, kb["id"], "pytest-live.txt", b"c")

    items = client.get(f"{KB}/{kb['id']}/documents", headers=auth_headers, params={"status": "pending", "page_size": 50}).json()["items"]
    assert {i["id"] for i in items} == {p1["id"], p2["id"]}
    assert all(i["chunk_rules"] is None for i in items)

    stats = client.get(f"{KB}/{kb['id']}", headers=auth_headers).json()
    assert stats["pending"] == 2 and stats["processing_count"] == 1 and stats["document_count"] == 3


def test_kb_detail_exposes_default_chunk_rules(client, auth_headers, kb):
    """表单初始值只从服务端取，前端不另写一份默认值。"""
    detail = client.get(f"{KB}/{kb['id']}", headers=auth_headers).json()
    assert detail["default_chunk_rules"] == default_chunk_rules(kb["chunk_size"], kb["chunk_overlap"]).model_dump()


# --------------------------------------------------------------------------- 预览


def test_preview_pending_and_ready_documents_without_touching_them(client, auth_headers, kb, blobstore, tmp_path):
    content = ("第一段" + "字" * 40 + "。\n\n第二段" + "词" * 40 + "。").encode("utf-8")
    doc = _upload(client, auth_headers, kb["id"], "pytest-preview.txt", content, auto_process=False).json()
    rules = {"chunk_size": 60, "chunk_overlap": 10}

    for status in ("pending", "ready"):
        db = SessionLocal()
        try:
            db.get(Document, doc["id"]).status = status
            db.commit()
        finally:
            db.close()
        r = _preview(client, auth_headers, kb["id"], doc["id"], rules)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["total"] == len(body["chunks"]) >= 2
        assert [c["index"] for c in body["chunks"]] == list(range(1, len(body["chunks"]) + 1))
        assert all(c["length"] == len(c["content"]) for c in body["chunks"])
        assert body["stats"]["min_length"] <= body["stats"]["avg_length"] <= body["stats"]["max_length"]
        assert body["available_sheets"] is None  # 只有 xlsx 给工作表名
        assert body["warnings"] == []

    # 不落库、不改文档、不写审计
    assert _chunk_count(doc["id"]) == 0
    assert _doc_fields(doc["id"], "status", "chunk_rules", "chunk_total") == {
        "status": "ready", "chunk_rules": None, "chunk_total": None,
    }
    assert _audits(client, auth_headers, doc["id"], "download") == []


def test_preview_returns_at_most_50_chunks_but_full_total(client, auth_headers, kb, blobstore):
    lines = "\n".join(f"第{i}段" + "内容" * 20 for i in range(1, 61))
    doc = _upload(client, auth_headers, kb["id"], "pytest-many.txt", lines.encode("utf-8"), auto_process=False).json()
    body = _preview(client, auth_headers, kb["id"], doc["id"], {"chunk_size": 50, "chunk_overlap": 0,
                                                                "separators": ["\n"]}).json()
    assert body["total"] == 60 and len(body["chunks"]) == 50
    assert body["chunks"][-1]["index"] == 50
    assert body["stats"]["max_length"] > 0


def test_preview_xlsx_lists_all_sheets(client, auth_headers, kb, blobstore, tmp_path):
    p = tmp_path / "w.xlsx"
    _make_xlsx(p)
    doc = _upload(client, auth_headers, kb["id"], "pytest-sheets.xlsx", p.read_bytes(), auto_process=False).json()
    body = _preview(client, auth_headers, kb["id"], doc["id"], {"chunk_size": 120, "chunk_overlap": 0}).json()
    assert body["available_sheets"] == ["药品", "空表", "库存"]
    assert body["total"] == 4


def test_preview_rejects_a_document_from_another_kb(client, auth_headers, kb, blobstore, embedding_model):
    other = client.post(f"{KB}", headers=auth_headers, json={
        "name": "pytest-other-kb-" + _uid(), "embedding_model_id": embedding_model["id"],
        "chunk_size": 200, "chunk_overlap": 20,
    }).json()
    try:
        doc = _upload(client, auth_headers, other["id"], "pytest-other.txt", b"abc", auto_process=False).json()
        r = _preview(client, auth_headers, kb["id"], doc["id"], {})
        assert r.status_code == 404 and r.json()["detail"] == "文档不存在"
    finally:
        client.delete(f"{KB}/{other['id']}", headers=auth_headers)


def test_preview_parse_failure_is_400(client, auth_headers, kb, blobstore):
    doc = _upload(client, auth_headers, kb["id"], "pytest-broken.xlsx", b"not a zip", auto_process=False).json()
    r = _preview(client, auth_headers, kb["id"], doc["id"], {})
    assert r.status_code == 400 and "解析失败" in r.json()["detail"]


def test_preview_returns_429_when_slots_are_full(client, auth_headers, kb, blobstore):
    slots = kb_route._preview_slots
    assert slots.acquire(blocking=False) and slots.acquire(blocking=False)
    try:
        doc = _upload(client, auth_headers, kb["id"], "pytest-busy.txt", b"abc", auto_process=False).json()
        r = _preview(client, auth_headers, kb["id"], doc["id"], {})
        assert r.status_code == 429 and "稍后再试" in r.json()["detail"]
    finally:
        slots.release()
        slots.release()


def test_preview_missing_object_is_404(client, auth_headers, kb, blobstore, monkeypatch):
    doc = _upload(client, auth_headers, kb["id"], "pytest-gone.txt", b"abc", auto_process=False).json()
    monkeypatch.setattr(kb_service, "stat_object", lambda name: None)
    assert _preview(client, auth_headers, kb["id"], doc["id"], {}).status_code == 404


# --------------------------------------------------------------------------- process


def _rules_dict(**overrides) -> dict:
    return ChunkRules(**overrides).model_dump()


def test_process_moves_pending_to_uploading_with_snapshot_and_queues(client, auth_headers, kb, blobstore):
    doc = _upload(client, auth_headers, kb["id"], "pytest-process.txt", b"hello", auto_process=False).json()
    rules = {"chunk_size": 300, "chunk_overlap": 30, "normalize_whitespace": True}
    r = client.post(f"{KB}/{kb['id']}/documents/process", headers=auth_headers,
                    json={"doc_ids": [doc["id"]], "chunk_rules": rules})
    assert r.status_code == 200, r.text
    assert r.json() == {"succeeded": [doc["id"]], "failed": []}
    fields = _doc_fields(doc["id"], "status", "chunk_rules", "processing_node", "heartbeat_at")
    assert fields["status"] == "uploading"
    assert fields["chunk_rules"] == ChunkRules(**rules).model_dump()  # 快照整份写入
    assert fields["processing_node"] == pipeline.NODE_NAME and fields["heartbeat_at"] is not None
    assert blobstore["scheduled"] == [doc["id"]]  # 提交之后才排队

    assert [a["detail"] for a in _audits(client, auth_headers, doc["id"], "process")] == [
        {"kb_id": kb["id"], "name": "pytest-process.txt"},
    ]


def test_process_twice_fails_with_not_pending(client, auth_headers, kb, blobstore):
    doc = _upload(client, auth_headers, kb["id"], "pytest-twice.txt", b"hello", auto_process=False).json()
    body = {"doc_ids": [doc["id"]], "chunk_rules": {}}
    assert client.post(f"{KB}/{kb['id']}/documents/process", headers=auth_headers, json=body).json()["succeeded"] == [doc["id"]]
    again = client.post(f"{KB}/{kb['id']}/documents/process", headers=auth_headers, json=body).json()
    assert again["succeeded"] == []
    assert again["failed"] == [{"id": doc["id"], "detail": "文档不在待处理状态"}]
    assert blobstore["scheduled"] == [doc["id"]]  # 第二次没有重复排队


def test_process_batch_is_independent_per_document(client, auth_headers, kb, blobstore):
    pending = [_upload(client, auth_headers, kb["id"], f"pytest-b{i}.txt", b"x", auto_process=False).json()["id"] for i in range(2)]
    ready = _upload(client, auth_headers, kb["id"], "pytest-b-ready.txt", b"y").json()["id"]
    db = SessionLocal()
    try:
        db.get(Document, ready).status = "ready"
        db.commit()
    finally:
        db.close()
    r = client.post(f"{KB}/{kb['id']}/documents/process", headers=auth_headers,
                    json={"doc_ids": [*pending, ready], "chunk_rules": {"chunk_size": 200}}).json()
    assert r["succeeded"] == pending
    assert r["failed"] == [{"id": ready, "detail": "文档不在待处理状态"}]
    assert set(_doc_fields(i, "status")["status"] for i in pending) == {"uploading"}
    assert _doc_fields(ready, "status", "chunk_rules") == {"status": "ready", "chunk_rules": None}


def test_process_dedupes_repeated_ids(client, auth_headers, kb, blobstore):
    doc = _upload(client, auth_headers, kb["id"], "pytest-dup.txt", b"x", auto_process=False).json()["id"]
    r = client.post(f"{KB}/{kb['id']}/documents/process", headers=auth_headers,
                    json={"doc_ids": [doc, doc], "chunk_rules": {}}).json()
    assert r == {"succeeded": [doc], "failed": []}


def test_pending_documents_reject_resume_and_reprocess(client, auth_headers, kb, blobstore):
    doc = _upload(client, auth_headers, kb["id"], "pytest-pending-ops.txt", b"x", auto_process=False).json()["id"]
    r = client.post(f"{KB}/{kb['id']}/documents/{doc}/resume", headers=auth_headers)
    assert r.status_code == 409 and r.json()["detail"] == "文档还没开始处理"
    r = client.post(f"{KB}/{kb['id']}/documents/{doc}/reprocess", headers=auth_headers)
    assert r.status_code == 409 and "还没开始处理" in r.json()["detail"]
    batch = client.post(f"{KB}/{kb['id']}/documents/batch", headers=auth_headers,
                        json={"ids": [doc], "action": "reprocess"}).json()
    assert batch["succeeded"] == [] and batch["failed"][0]["id"] == doc
    assert _doc_fields(doc, "status")["status"] == "pending"  # 原状态不动


def test_startup_resume_ignores_pending_documents(kb):
    db = SessionLocal()
    try:
        pending = Document(kb_id=kb["id"], name="pytest-still-pending.txt", file_type="txt",
                           file_path="pytest/none", status="pending")
        db.add(pending)
        db.commit()
        pending_id = pending.id
    finally:
        db.close()
    scheduled: list = []
    pipeline.resume_stalled_documents(scheduled.append)
    assert pending_id not in scheduled


def test_delete_document_and_kb_still_work_for_pending(client, auth_headers, kb, blobstore, embedding_model):
    doc = _upload(client, auth_headers, kb["id"], "pytest-del-pending.txt", b"x", auto_process=False).json()["id"]
    assert client.delete(f"{KB}/{kb['id']}/documents/{doc}", headers=auth_headers).status_code == 200
    assert _doc_fields(doc, "id") == {"id": None}


# --------------------------------------------------------------------------- 快照：续处理 / 重新解析


_PARAGRAPHS = "\n\n".join(f"第{i}段" + "字" * 28 for i in range(1, 26))  # 按快照规则正好 25 片


def _expected_total(tmp_path, rules: ChunkRules, text: str = _PARAGRAPHS, ext: str = "txt") -> int:
    p = tmp_path / f"expected.{ext}"
    p.write_text(text, encoding="utf-8")
    return len(build_chunks(str(p), ext, rules))


def test_resume_continues_on_snapshot_after_kb_chunk_size_changed(client, auth_headers, kb, blobstore,
                                                                 tmp_path, monkeypatch, ingest_opts):
    rules = ChunkRules(chunk_size=50, chunk_overlap=0, separators=["\n\n"])
    assert _expected_total(tmp_path, rules) == 25
    doc = _upload(client, auth_headers, kb["id"], "pytest-resume-snapshot.txt", _PARAGRAPHS.encode("utf-8"),
                  auto_process=False).json()["id"]
    assert client.post(f"{KB}/{kb['id']}/documents/process", headers=auth_headers,
                       json={"doc_ids": [doc], "chunk_rules": rules.model_dump()}).json()["succeeded"] == [doc]

    ingest_opts(batch_size=10)
    _serve_pipeline(monkeypatch, blobstore)
    calls: list = []
    monkeypatch.setattr(pipeline, "embed_texts_detailed", _embed_stub(calls, fail_at=3))  # 落 20 片后断掉
    pipeline.process_document(doc)
    assert _doc_fields(doc, "status", "chunk_count") == {"status": "failed", "chunk_count": 20}

    # 改知识库参数：不读快照的话总数会变成 1 片，续处理只能整篇重做
    assert client.put(f"{KB}/{kb['id']}", headers=auth_headers,
                      json={"name": kb["name"], "description": "", "chunk_size": 5000, "chunk_overlap": 0}).status_code == 200
    assert _expected_total(tmp_path, ChunkRules(chunk_size=5000, chunk_overlap=0)) == 1

    assert client.post(f"{KB}/{kb['id']}/documents/{doc}/resume", headers=auth_headers).status_code == 200
    resumed: list = []
    monkeypatch.setattr(pipeline, "embed_texts_detailed", _embed_stub(resumed))
    pipeline.process_document(doc, resume=True)
    assert resumed == [5]  # 只补第 20 片之后的 5 片
    fields = _doc_fields(doc, "status", "chunk_total", "chunk_count", "chunk_rules")
    assert fields["status"] == "ready" and fields["chunk_total"] == 25 and fields["chunk_count"] == 25
    assert fields["chunk_rules"] == rules.model_dump()


def test_reprocess_rebuilds_on_snapshot_after_kb_chunk_size_changed(client, auth_headers, kb, blobstore,
                                                                   tmp_path, monkeypatch, ingest_opts):
    rules = ChunkRules(chunk_size=50, chunk_overlap=0, separators=["\n\n"])
    doc = _upload(client, auth_headers, kb["id"], "pytest-reprocess-snapshot.txt", _PARAGRAPHS.encode("utf-8"),
                  auto_process=False).json()["id"]
    client.post(f"{KB}/{kb['id']}/documents/process", headers=auth_headers,
                json={"doc_ids": [doc], "chunk_rules": rules.model_dump()})
    ingest_opts(batch_size=100)
    _serve_pipeline(monkeypatch, blobstore)
    monkeypatch.setattr(pipeline, "embed_texts_detailed", _embed_stub([]))
    pipeline.process_document(doc)
    assert _doc_fields(doc, "chunk_total")["chunk_total"] == 25

    client.put(f"{KB}/{kb['id']}", headers=auth_headers,
               json={"name": kb["name"], "description": "", "chunk_size": 5000, "chunk_overlap": 0})
    assert client.post(f"{KB}/{kb['id']}/documents/{doc}/reprocess", headers=auth_headers).status_code == 200
    assert _doc_fields(doc, "chunk_rules")["chunk_rules"] == rules.model_dump()  # 重新解析不清快照
    monkeypatch.setattr(pipeline, "embed_texts_detailed", _embed_stub([]))
    pipeline.process_document(doc)
    assert _doc_fields(doc, "chunk_total", "status") == {"chunk_total": 25, "status": "ready"}


def test_legacy_upload_keeps_null_snapshot_and_uses_kb_params(client, auth_headers, kb, blobstore,
                                                             tmp_path, monkeypatch, ingest_opts):
    text = ("第一段" + "甲" * 150 + "。\n\n第二段" + "乙" * 150 + "。")
    doc = _upload(client, auth_headers, kb["id"], "pytest-legacy-ingest.txt", text.encode("utf-8")).json()["id"]
    assert _doc_fields(doc, "chunk_rules")["chunk_rules"] is None and blobstore["scheduled"] == [doc]

    ingest_opts(batch_size=100)
    _serve_pipeline(monkeypatch, blobstore)
    monkeypatch.setattr(pipeline, "embed_texts_detailed", _embed_stub([]))
    pipeline.process_document(doc)
    expected = _expected_total(tmp_path, default_chunk_rules(kb["chunk_size"], kb["chunk_overlap"]), text=text)
    assert _doc_fields(doc, "chunk_total", "chunk_count") == {"chunk_total": expected, "chunk_count": expected}
    assert expected == 2  # kb 的 chunk_size=200：两段各一片


def test_preview_total_equals_processed_chunk_total(client, auth_headers, kb, blobstore,
                                                    monkeypatch, ingest_opts):
    text = "\n\n".join(f"第{i}段" + "测" * 50 for i in range(1, 9))
    doc = _upload(client, auth_headers, kb["id"], "pytest-preview-equal.txt", text.encode("utf-8"),
                  auto_process=False).json()["id"]
    rules = {"chunk_size": 60, "chunk_overlap": 0, "separators": ["\n\n"]}
    preview = _preview(client, auth_headers, kb["id"], doc, rules).json()
    assert preview["total"] >= 2

    assert client.post(f"{KB}/{kb['id']}/documents/process", headers=auth_headers,
                       json={"doc_ids": [doc], "chunk_rules": rules}).json()["succeeded"] == [doc]
    ingest_opts(batch_size=100)
    _serve_pipeline(monkeypatch, blobstore)
    monkeypatch.setattr(pipeline, "embed_texts_detailed", _embed_stub([]))
    pipeline.process_document(doc)
    assert _doc_fields(doc, "chunk_total", "chunk_count") == {
        "chunk_total": preview["total"], "chunk_count": preview["total"],
    }
    assert _chunk_count(doc) == preview["total"]
