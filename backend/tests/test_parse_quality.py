"""解析质量补齐（KB-06）：Word 表格、Excel 多工作表、GBK 编码、Markdown 超长小节、0 切片落 failed。

全部直测解析器 / 分片函数；只有"0 切片走流水线"一条用库（下载、解析、向量化照 tests 里已有方式打桩）。
"""
from __future__ import annotations

import pytest

from app.rag import parser, pipeline


# --------------------------------------------------------------------------- Word 表格

def test_docx_keeps_table_between_paragraphs(tmp_path):
    """正文顺序里的表格不能整块丢：段落-表格-段落的顺序要保留，每行都带表头与行号。"""
    docx = pytest.importorskip("docx")
    d = docx.Document()
    d.add_paragraph("第一章 总则", style="Heading 1")
    d.add_paragraph("表格前的段落")
    table = d.add_table(rows=3, cols=2)
    table.cell(0, 0).text = "项目"
    table.cell(0, 1).text = "说明"
    table.cell(1, 0).text = "名称"
    table.cell(1, 1).text = "示例"
    table.cell(2, 0).text = "数量"
    table.cell(2, 1).text = "三个"
    d.add_paragraph("表格后的段落")
    path = tmp_path / "t.docx"
    d.save(str(path))

    chunks = parser.parse_docx(str(path))
    contents = [c["content"] for c in chunks]
    assert contents == [
        "第一章 总则",
        "表格前的段落",
        "项目: 名称 | 说明: 示例",
        "项目: 数量 | 说明: 三个",
        "表格后的段落",
    ]
    table_chunks = [c for c in chunks if c["meta"].get("style") == "Table"]
    assert len(table_chunks) == 2
    assert table_chunks[0]["meta"] == {"type": "docx", "heading": "第一章 总则", "style": "Table", "table": 1, "row": 2}
    assert table_chunks[1]["meta"]["row"] == 3
    # 表格片段夹在两个段落之间（顺序与正文一致）
    assert contents.index("表格前的段落") < contents.index(table_chunks[0]["content"]) < contents.index("表格后的段落")


def test_docx_single_row_table_and_merged_cells(tmp_path):
    """只有一行的表格直接拼单元格；合并单元格在 docx 里会重复出现，按 _tc 去重后再拼。"""
    docx = pytest.importorskip("docx")
    d = docx.Document()
    one = d.add_table(rows=1, cols=2)
    one.cell(0, 0).text = "甲"
    one.cell(0, 1).text = "乙"
    merged = d.add_table(rows=2, cols=2)
    merged.cell(0, 0).text = "列一"
    merged.cell(0, 1).text = "列二"
    cell = merged.cell(1, 0).merge(merged.cell(1, 1))
    cell.text = "合并内容"
    path = tmp_path / "m.docx"
    d.save(str(path))

    contents = [c["content"] for c in parser.parse_docx(str(path))]
    assert "甲 | 乙" in contents
    assert "列一: 合并内容" in contents
    assert "合并内容 | 合并内容" not in contents


# --------------------------------------------------------------------------- Excel 多工作表

def test_xlsx_reads_every_sheet_with_sheet_meta(tmp_path):
    """xlsx 不能只读活动表：三张表的行都要入库，meta.sheet 记对工作表名。"""
    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.Workbook()
    first = wb.active
    first.title = "首页"
    first.append(["产品", "价格"])
    first.append(["鼠标", 99])
    second = wb.create_sheet("第二表")
    second.append(["城市", "人口"])
    second.append(["北京", 2000])
    third = wb.create_sheet("第三表")
    third.append(["a", "b"])
    third.append(["1", "2"])
    wb.create_sheet("空表")
    path = tmp_path / "multi.xlsx"
    wb.save(str(path))

    chunks = parser.parse_table(str(path), "xlsx")
    assert {c["meta"]["sheet"] for c in chunks} == {"首页", "第二表", "第三表"}
    by_content = {c["content"]: c["meta"] for c in chunks}
    assert by_content["产品: 鼠标 | 价格: 99"]["row"] == 2
    assert by_content["产品: 鼠标 | 价格: 99"]["sheet"] == "首页"
    assert by_content["城市: 北京 | 人口: 2000"]["sheet"] == "第二表"
    assert by_content["a: 1 | b: 2"]["sheet"] == "第三表"


# --------------------------------------------------------------------------- 编码

def test_gbk_text_and_csv_are_decoded(tmp_path):
    """GBK 文件（Windows 上导出的 txt/csv 很常见）不能抛 UnicodeDecodeError。"""
    txt = tmp_path / "gbk.txt"
    txt.write_bytes("知识库检索增强生成".encode("gb18030"))
    assert parser.parse_text(str(txt))[0]["content"] == "知识库检索增强生成"

    csv_path = tmp_path / "gbk.csv"
    csv_path.write_bytes("姓名,城市\n张三,北京\n".encode("gb18030"))
    chunks = parser.parse_table(str(csv_path), "csv")
    assert chunks[0]["content"] == "姓名: 张三 | 城市: 北京"


def test_unreadable_encoding_raises_readable_error(tmp_path):
    f = tmp_path / "bad.txt"
    f.write_bytes(b"\xff\xff\xff")
    with pytest.raises(ValueError) as ei:
        parser.parse_text(str(f))
    assert "UTF-8" in str(ei.value) and "GBK" in str(ei.value)


# --------------------------------------------------------------------------- Markdown 超长小节

def test_markdown_long_section_is_split_by_length():
    """只有一个标题的 6000 字小节：按标题切完还要按长度继续切，不能整段成一个超大切片。"""
    content = "# 标题\n" + "知识库检索增强生成。" * 600
    assert len(content) > 6000
    chunks = pipeline.chunk_segments([{"content": content, "meta": {"type": "markdown"}}], "md", 500, 50)
    assert len(chunks) >= 12
    assert all(isinstance(c["meta"].get("headings"), dict) for c in chunks)  # 子片仍带着小节标题信息
    assert "".join(c["content"] for c in chunks).count("知识库") >= 600


# --------------------------------------------------------------------------- 0 切片

def test_empty_parse_error_messages_by_type():
    """0 切片的原因按文件类型区分：PDF 空结果、OCR 无结果、内容为空，用户能据此自助处理。"""
    assert "解析结果为空" in pipeline._empty_parse_error("pdf")
    assert "OCR" in pipeline._empty_parse_error("png")
    assert "内容为空" in pipeline._empty_parse_error("txt")


@pytest.fixture
def kb_doc(client, auth_headers, embedding_model):
    from app.db.models import Document
    from app.db.session import SessionLocal

    kb_id = client.post("/api/v1/knowledge-bases", headers=auth_headers,
                        json={"name": "pytest-parse-quality-kb", "embedding_model_id": embedding_model["id"],
                              "chunk_size": 200, "chunk_overlap": 10}).json()["id"]
    db = SessionLocal()
    try:
        doc = Document(kb_id=kb_id, name="scan.pdf", file_type="pdf", file_path="pytest/none", status="uploading")
        db.add(doc)
        db.commit()
        doc_id = doc.id
    finally:
        db.close()
    try:
        yield kb_id, doc_id
    finally:
        client.delete(f"/api/v1/knowledge-bases/{kb_id}", headers=auth_headers)


def test_empty_pdf_marks_document_failed(monkeypatch, kb_doc):
    """解析后 0 切片的 PDF：0 切片不能再标 ready，要让用户看到"未提取到文本"的原因。"""
    from app.db.models import Document
    from app.db.session import SessionLocal

    _, doc_id = kb_doc
    monkeypatch.setattr(pipeline, "download_file", lambda remote, local: open(local, "wb").close())
    monkeypatch.setattr(pipeline, "parse_document", lambda path, ft, **_kw: [{"content": "", "meta": {"type": "pdf"}}])

    def _embed(*a, **kw):
        raise AssertionError("0 切片不应调用向量服务")

    monkeypatch.setattr(pipeline, "embed_texts_detailed", _embed)
    pipeline.process_document(doc_id)
    db = SessionLocal()
    try:
        doc = db.get(Document, doc_id)
        assert doc.status == "failed"
        assert "解析结果为空" in doc.error
        assert doc.chunk_count == 0 and doc.chunk_total == 0 and doc.finished_at is not None
    finally:
        db.close()
