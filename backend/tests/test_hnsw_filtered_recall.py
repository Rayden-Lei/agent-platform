"""HNSW 过滤条件下召回不足（docs/15 KB-10，2.3 第 17 条）。

问题：`document_chunks` 上每个维度一个部分 HNSW 索引（只按"该列非空"建，不含 kb_id）。
pgvector 的 HNSW 扫描先按 ef_search 取近似近邻、再套 WHERE 过滤 —— 别的库切片多、本库切片少时，
候选里本库的行不够，返回条数少于 LIMIT，极端情况一条都没有（小库在大实例里"检索不到"，且不报错）。

对策（两套环境都要能跑）：
- 所有版本：把 hnsw.ef_search 提到配置值（默认 100，pgvector 默认 40）；
- pgvector ≥ 0.8：再开 hnsw.iterative_scan=relaxed_order + hnsw.max_scan_tuples，过滤耗尽候选时继续扫；
- pgvector < 0.8（云服务器 0.6.0）：只设 ef_search，不设迭代扫描参数（会报参数不存在）；
- 以上都补不齐时（取回行数 < LIMIT 且 COUNT 证明确实漏了）：在上限内关掉索引扫描做一次精确兜底，
  与 pgvector 版本无关。ef_search 最大 1000，大实例里必然不够数，所以兜底不是可选项。

本文件盯六件事：
1. 过滤召回不足能复现，修复后按 min(top_k*3, 本库实际条数) 取回；
2. 版本 < 0.8 时只执行 ef_search，不执行 iterative_scan / max_scan_tuples；
3. 版本探测失败不影响检索（降级为只设 ef_search，且只记一次 WARNING）；
4. retrieve_with_stats 的 stats 带 vector_candidates / iterative_scan / exact_fallback，现有字段不变；
5. 精确兜底：小库能补齐、超上限时跳过不报错、本库本来就少时不触发、无论成败都恢复 enable_indexscan；
6. 配置越界时启动即报错（不是运行时静默用错值）。

造数全部直接写 document_chunks（本机测试库的 1024 维列），不调真实向量模型；
表很小时规划器会选顺序扫描（结果精确、复现不了问题），用例里用 SET 关掉顺序扫描与排序，
把查询逼到 HNSW 索引上 —— 这是复现的前提，不是业务行为。位图扫描保持开启：精确兜底要靠它。
"""
from __future__ import annotations

import random
import threading
import time
import uuid

import pytest
from pydantic import ValidationError
from sqlalchemy import event, text
from sqlalchemy.exc import OperationalError, SQLAlchemyError

from app.config import Settings, settings
from app.db.models import Document, DocumentChunk, KnowledgeBase
from app.db.session import SessionLocal, engine
from app.rag import embedding_dims, retriever
from app.services import embedding_model_service

DIM = 1024
KB = "/api/v1/knowledge-bases"

# 别的库切片数 / 本库切片数。400 对 20 是在本机实测能稳定复现"ef=10 时只召回 0 条"的比例：
# 别的库把 ef_search 个候选几乎占满，本库的行排在其后，过滤后一条不剩。
OTHER_CHUNKS = 400
OWN_CHUNKS = 20

# 造数只用前几维、其余补 0：真实 embedding 的内在维度远低于名义维度（同一批文本的向量高度相关），
# 而 1024 维均匀随机向量彼此近似正交、在 HNSW 图里散得到处都是 —— 那种数据连迭代扫描也补不齐，
# 复现不出"本库切片聚成一簇、被别的库整簇挤出去"的真实形态。
VECTOR_ACTIVE_DIMS = 8

# 造数用固定种子的独立 Random 实例：不污染全局 random 状态，失败时也能按同一组数据复现。
_RNG_SEED = 20261207

# 两个簇的扰动幅度：别的库 0.05（紧贴查询方向，排在近邻最前），本库 0.3（同簇、整体更远）。
# 实测这组参数下"ef=10 + 不开迭代扫描"稳定返回 0 条，"ef=100 + relaxed_order"稳定返回全部 20 条。
OTHER_SCALE = 0.05
OWN_SCALE = 0.3


def _uid() -> str:
    return uuid.uuid4().hex[:6]


def _rand_vec(scale: float, rng: random.Random) -> list[float]:
    """e1 方向上、前 VECTOR_ACTIVE_DIMS 维带 scale 幅度扰动的向量。

    scale 越大离查询方向越远：别的库用 0.05（近）、本库用 0.3（远但同簇），
    于是 HNSW 的近邻候选先被别的库占满，本库的行被过滤条件整簇排除 —— 这正是 KB-10 的场景。
    rng 由调用方传入：同一个用例里的几百条向量要来自同一个固定序列，且不碰全局 random 状态。
    """
    head = [1.0] + [rng.random() * scale for _ in range(VECTOR_ACTIVE_DIMS - 1)]
    return head + [0.0] * (DIM - VECTOR_ACTIVE_DIMS)


@pytest.fixture(autouse=True)
def _reset_pgvector_probe(monkeypatch):
    """每个用例都从"未探测"开始。

    版本探测结果缓存在模块级、进程内只成功探测一次，不重置的话前一个用例探测到的 0.8.7
    会让后面的探测用例直接读到缓存，用例之间互相影响。
    """
    monkeypatch.setattr(retriever, "_PGVECTOR_VERSION", None)
    monkeypatch.setattr(retriever, "_PGVECTOR_PROBE_OK", False)
    monkeypatch.setattr(retriever, "_PGVECTOR_PROBE_FAILED_AT", None)


@pytest.fixture
def hnsw_kb(client, auth_headers):
    """1024 维的测试知识库（绑一个启用中的向量模型，检索才不会被判 KBUnsearchable）。"""
    model = client.post("/api/v1/embedding-models", headers=auth_headers, json={
        "name": f"pytest-hnsw-model-{_uid()}", "provider": "openai",
        "api_base": "https://pytest.invalid/v1", "api_key": "pytest-key",
        "model_name": "pytest-embed-model", "dim": DIM, "request_size": 20, "is_enabled": True,
    })
    assert model.status_code == 200, model.text
    model_id = model.json()["id"]
    kb = client.post(KB, headers=auth_headers, json={
        "name": f"pytest-hnsw-kb-{_uid()}", "embedding_model_id": model_id,
        "chunk_size": 200, "chunk_overlap": 0,
    })
    assert kb.status_code == 200, kb.text
    kb_id = kb.json()["id"]
    try:
        yield kb_id
    finally:
        client.delete(f"{KB}/{kb_id}", headers=auth_headers)
        client.delete(f"/api/v1/embedding-models/{model_id}", headers=auth_headers)


def _add_doc(kb_id: int) -> int:
    db = SessionLocal()
    try:
        doc = Document(kb_id=kb_id, name="pytest-hnsw.txt", file_path="pytest/unused.txt",
                       file_type="txt", status="ready")
        db.add(doc)
        db.commit()
        return doc.id
    finally:
        db.close()


def _add_chunks(kb_id: int, vectors: list[list[float]], prefix: str) -> int:
    """批量写切片（一批 commit）：几百行逐行 commit 会让用例慢到不可接受。"""
    doc_id = _add_doc(kb_id)
    column = embedding_dims.column_name(DIM)
    db = SessionLocal()
    try:
        db.bulk_save_objects([
            DocumentChunk(doc_id=doc_id, kb_id=kb_id, content=f"{prefix}{i}", token_count=1,
                          meta={}, **{column: vec})
            for i, vec in enumerate(vectors)
        ])
        db.commit()
    finally:
        db.close()
    return doc_id


def _seed_other_kb(kb_id: int, count: int = OTHER_CHUNKS) -> int:
    """另一个知识库的切片：检索时它们也在同一张表里，把 HNSW 的候选名额占掉。

    为什么另建一个库而不是复用同一个：本任务的场景就是"同一实例里别的库切片很多、本库很少"，
    共用一个库就构造不出过滤条件。返回 other 库 id 供调用方清理。
    """
    rng = random.Random(_RNG_SEED)
    db = SessionLocal()
    try:
        model_id = db.get(KnowledgeBase, kb_id).embedding_model_id
        other = KnowledgeBase(name=f"pytest-hnsw-other-{_uid()}", embedding_model_id=model_id,
                              chunk_size=200, chunk_overlap=0)
        db.add(other)
        db.commit()
        other_id = other.id
    finally:
        db.close()
    _add_chunks(other_id, [_rand_vec(OTHER_SCALE, rng) for _ in range(count)], "other-")
    return other_id


def _drop_kb(kb_id: int) -> None:
    db = SessionLocal()
    try:
        db.execute(text("DELETE FROM knowledge_bases WHERE id = :i"), {"i": kb_id})
        db.commit()
    finally:
        db.close()


@pytest.fixture
def seeded(client, auth_headers, hnsw_kb, monkeypatch):
    """别的库 400 条 + 本库 20 条；查询向量固定，embed_query 打桩（不连真实向量服务）。"""
    other_id = _seed_other_kb(hnsw_kb)
    own_rng = random.Random(_RNG_SEED + 1)
    _add_chunks(hnsw_kb, [_rand_vec(OWN_SCALE, own_rng) for _ in range(OWN_CHUNKS)], "own-")
    query_vec = [1.0] + [0.0] * (DIM - 1)
    monkeypatch.setattr(retriever, "embed_query", lambda text_, spec=None: query_vec)
    monkeypatch.setattr(settings, "RERANK_PROVIDER", "")
    try:
        yield hnsw_kb
    finally:
        _drop_kb(other_id)


def _force_hnsw(db) -> None:
    """把向量查询逼到 HNSW 索引上：表小的时候规划器会选顺序扫描（结果精确，复现不了问题）。

    只关顺序扫描和排序：排序关掉后"位图扫描 + Sort"变贵，规划器改走 HNSW（它本身就按距离吐行）。
    位图扫描必须保持开启 —— 精确兜底要关掉索引扫描，HNSW 不支持位图扫描，那时正是靠
    kb_id 的位图索引 + Sort 走精确路径；三个都关掉的话规划器没有别的选择，仍会挑"被禁用"的
    HNSW（EXPLAIN 里标 Disabled: true），兜底就白做了。
    """
    db.execute(text("SET LOCAL enable_seqscan = off"))
    db.execute(text("SET LOCAL enable_sort = off"))


def _collect_vector(kb_id: int, top_k: int = 3, *, ef_search: int | None = None,
                    monkeypatch=None) -> tuple[list, dict]:
    """在同一个事务里调向量召回，返回 (候选列表, 诊断字典)。

    用 SessionLocal + 显式事务而不是 db.query：SET LOCAL 只在事务内有效，
    autocommit 下每条语句各成一个事务，设置会立刻失效。
    """
    if monkeypatch is not None and ef_search is not None:
        monkeypatch.setattr(settings, "RAG_HNSW_EF_SEARCH", ef_search)
    db = SessionLocal()
    diag: dict = {}
    try:
        kb = db.get(KnowledgeBase, kb_id)
        spec = embedding_model_service.spec_for_kb(db, kb)
        column = embedding_dims.orm_column(spec.dim)
        _force_hnsw(db)
        candidates = retriever._collect_candidates(db, kb_id, "查询", top_k, "vector", spec, column, diag=diag)
        return candidates, diag
    finally:
        db.close()


# ---------- 1. 过滤召回不足：基线现象 + 迭代扫描修复 ----------

def test_ef_search_alone_cannot_fill_small_kb_in_large_instance(seeded, monkeypatch):
    """基线：只有 ef_search、既没有迭代扫描也不做精确兜底时，小库补不齐（本库 20 条只召回一部分甚至 0 条）。

    这条固化的是**现象**而不是期望行为：它证明"把 ef_search 提到配置值"这条路在 0.6 上不够用，
    也是精确兜底存在的理由。兜底上限设为 0 来模拟"没有兜底"的上一版行为。
    真正防回归的是下面几条：
    - test_hnsw_iterative_scan_restores_filtered_recall（0.8 迭代扫描）；
    - test_exact_fallback_fills_small_kb_on_pgvector_06（0.6 精确兜底）；
    - test_exact_fallback_skipped_when_kb_too_large / test_no_exact_fallback_when_hnsw_already_complete
      （兜底的触发条件）。
    """
    monkeypatch.setattr(retriever, "_EXACT_FALLBACK_MAX_ROWS", 0)
    monkeypatch.setattr(retriever, "pgvector_version", lambda db: (0, 6, 0))
    candidates, diag = _collect_vector(seeded, top_k=10, ef_search=10, monkeypatch=monkeypatch)
    assert diag["iterative_scan"] is False
    assert diag["vector_candidates"] < OWN_CHUNKS, (
        f"ef_search=10 时应复现召回不足，实际取回 {diag['vector_candidates']} 条 / 本库 {OWN_CHUNKS} 条"
    )
    assert len(candidates) < OWN_CHUNKS


def test_hnsw_iterative_scan_restores_filtered_recall(seeded, monkeypatch):
    """修复后：开了迭代扫描，过滤掉的候选会被继续补齐，按 min(top_k*3, 本库实际条数) 返回。

    top_k=10 → LIMIT 30 > 本库 20 条，所以期望恰好 20 条（全部本库切片）。
    """
    monkeypatch.setattr(retriever, "pgvector_version", lambda db: (0, 8, 7))
    candidates, diag = _collect_vector(seeded, top_k=10, ef_search=100, monkeypatch=monkeypatch)
    assert diag["iterative_scan"] is True
    assert diag["vector_candidates"] == OWN_CHUNKS, (
        f"迭代扫描应补齐到本库全部 {OWN_CHUNKS} 条，实际 {diag['vector_candidates']} 条"
    )
    assert len(candidates) == OWN_CHUNKS
    # relaxed_order 下返回顺序可能倒挂：vector_rank 必须按距离升序重排后编号
    ranks = sorted(c["vector_rank"] for c in candidates)
    assert ranks == list(range(1, OWN_CHUNKS + 1)), "vector_rank 必须是从 1 开始的连续排名"
    scores = [c["vector_score"] for c in sorted(candidates, key=lambda c: c["vector_rank"])]
    assert scores == sorted(scores, reverse=True), "重排后 vector_score 必须随排名单调下降"


def test_vector_rank_follows_distance_under_relaxed_order(seeded, monkeypatch):
    """relaxed_order 允许"大致有序"地吐行：取回后必须按距离重排，否则 RRF 的向量排名不可信。

    判据不看 SQL 返回顺序（那是 pgvector 的实现细节），只看最终 vector_rank 与 vector_score 是否一致：
    rank 越小分数越高，且相邻两条不会出现分数倒挂。
    """
    monkeypatch.setattr(retriever, "pgvector_version", lambda db: (0, 8, 7))
    candidates, _ = _collect_vector(seeded, top_k=10, ef_search=100, monkeypatch=monkeypatch)
    by_rank = sorted(candidates, key=lambda c: c["vector_rank"])
    for prev, nxt in zip(by_rank, by_rank[1:]):
        assert prev["vector_score"] >= nxt["vector_score"], "vector_rank 必须严格按距离（分数降序）编号"


# ---------- 1b. 精确兜底（pgvector 0.6 也必需） ----------

def test_exact_fallback_fills_small_kb_on_pgvector_06(seeded, monkeypatch):
    """0.6 只有 ef_search 可调、没有迭代扫描：ef_search 最多 1000，大实例里必然补不齐，
    所以取回行数 < LIMIT 且 COUNT 证明确实漏了时，必须在上限内做一次精确兜底。

    ef_search=10 时 HNSW 先被别的库占满、本库 20 条几乎一条都取不到（见基线用例），
    兜底关掉索引扫描重跑同一条查询后应拿回本库全部 20 条，diag 记 used。
    """
    monkeypatch.setattr(retriever, "pgvector_version", lambda db: (0, 6, 0))
    candidates, diag = _collect_vector(seeded, top_k=10, ef_search=10, monkeypatch=monkeypatch)
    assert diag["iterative_scan"] is False
    assert diag["exact_fallback"] == "used"
    assert diag["vector_candidates"] == OWN_CHUNKS, (
        f"精确兜底应补齐到本库全部 {OWN_CHUNKS} 条，实际 {diag['vector_candidates']} 条"
    )
    assert len(candidates) == OWN_CHUNKS
    # 兜底结果仍按距离重排、vector_rank 从 1 连续编号
    ranks = sorted(c["vector_rank"] for c in candidates)
    assert ranks == list(range(1, OWN_CHUNKS + 1)), "精确兜底后 vector_rank 必须是从 1 开始的连续排名"


def test_exact_fallback_skipped_when_kb_too_large(seeded, monkeypatch, caplog):
    """本库符合条件的行数超过兜底上限时不重跑，只记一条 INFO（kb_id、COUNT、已返回数），不报错。

    上限调成 10（本库 20 条）来触发：结果就是 HNSW 原样返回的那几条，不能因为"没兜底"变成 500。
    """
    monkeypatch.setattr(retriever, "_EXACT_FALLBACK_MAX_ROWS", 10)
    monkeypatch.setattr(retriever, "pgvector_version", lambda db: (0, 6, 0))
    with caplog.at_level("INFO", logger="app.rag.retriever"):
        candidates, diag = _collect_vector(seeded, top_k=10, ef_search=10, monkeypatch=monkeypatch)
    assert diag["exact_fallback"] == "skipped_too_large"
    assert diag["vector_candidates"] < OWN_CHUNKS, "超上限时不应兜底，保持 HNSW 的原始结果"
    assert len(candidates) == diag["vector_candidates"]
    assert any("精确兜底" in r.message and str(seeded) in r.message for r in caplog.records), (
        "跳过兜底必须留下可排查的 INFO（含 kb_id 与行数）"
    )


def test_no_exact_fallback_when_hnsw_already_complete(hnsw_kb, monkeypatch):
    """本库切片本来就少于 LIMIT：第一次查询已经给全，COUNT 等于返回数，不该再跑一次向量查询。

    这里不强制 HNSW：5 行的小表规划器会走精确计划（结果就是"已给全"的状态），而测试库的
    HNSW 图里累积了历次用例的已删节点，强制走 HNSW 会让这条用例变成"图里死节点太多"的测试，
    与触发条件无关。判据是"只发过一条带距离运算的查询"——兜底若是无条件执行，这里会看到两条。
    """
    rng = random.Random(_RNG_SEED + 2)
    _add_chunks(hnsw_kb, [_rand_vec(OWN_SCALE, rng) for _ in range(5)], "few-")
    monkeypatch.setattr(retriever, "embed_query", lambda text_, spec=None: [1.0] + [0.0] * (DIM - 1))
    monkeypatch.setattr(retriever, "pgvector_version", lambda db: (0, 6, 0))
    db = SessionLocal()
    distance_stmts: list[str] = []

    def _record(conn, cursor, statement, parameters, context, executemany):
        if "<=>" in statement:
            distance_stmts.append(statement)

    event.listen(engine, "before_cursor_execute", _record)
    try:
        kb = db.get(KnowledgeBase, hnsw_kb)
        spec = embedding_model_service.spec_for_kb(db, kb)
        column = embedding_dims.orm_column(spec.dim)
        diag: dict = {}
        retriever._collect_candidates(db, hnsw_kb, "查询", 10, "vector", spec, column, diag=diag)
        assert diag["exact_fallback"] is None
        assert diag["vector_candidates"] == 5
        assert len(distance_stmts) == 1, f"不该执行第二次向量查询，实际 {len(distance_stmts)} 条：{distance_stmts}"
    finally:
        event.remove(engine, "before_cursor_execute", _record)
        db.rollback()
        db.close()


def test_exact_fallback_restores_enable_indexscan(seeded, monkeypatch):
    """兜底会关掉索引扫描；用完必须恢复原值，否则同一事务里后面的关键词召回也被关掉索引扫描。"""
    monkeypatch.setattr(retriever, "pgvector_version", lambda db: (0, 6, 0))
    monkeypatch.setattr(settings, "RAG_HNSW_EF_SEARCH", 10)
    db = SessionLocal()
    try:
        kb = db.get(KnowledgeBase, seeded)
        spec = embedding_model_service.spec_for_kb(db, kb)
        column = embedding_dims.orm_column(spec.dim)
        _force_hnsw(db)
        before = db.execute(text("SELECT current_setting('enable_indexscan')")).scalar()
        diag: dict = {}
        retriever._collect_candidates(db, seeded, "查询", 10, "vector", spec, column, diag=diag)
        after = db.execute(text("SELECT current_setting('enable_indexscan')")).scalar()
        assert diag["exact_fallback"] == "used"
        assert before == "on"
        assert after == before, "兜底结束后 enable_indexscan 必须恢复原值"
    finally:
        db.rollback()
        db.close()


def test_exact_fallback_restores_enable_indexscan_when_query_fails(seeded, monkeypatch):
    """兜底查询在数据库层失败（语句被取消、超时等）时也要恢复原值，且不能把事务留在 aborted。

    用"第二条带距离运算的语句换成 SELECT 1/0"制造真实的数据库错误：pgvector 查询本身没有
    可注入的失败点，而真实错误会 abort 事务 —— 这正是必须在保存点里跑兜底查询的原因。
    """
    monkeypatch.setattr(retriever, "pgvector_version", lambda db: (0, 6, 0))
    monkeypatch.setattr(settings, "RAG_HNSW_EF_SEARCH", 10)
    db = SessionLocal()
    real_execute = db.execute
    distance_calls = {"n": 0}

    def _flaky(clause, *args, **kwargs):
        if "<=>" in str(clause):
            distance_calls["n"] += 1
            if distance_calls["n"] == 2:
                return real_execute(text("SELECT 1 / 0"))  # 真实 DB 错误 → 事务 aborted
        return real_execute(clause, *args, **kwargs)

    try:
        kb = db.get(KnowledgeBase, seeded)
        spec = embedding_model_service.spec_for_kb(db, kb)
        column = embedding_dims.orm_column(spec.dim)
        _force_hnsw(db)
        db.execute = _flaky
        with pytest.raises(SQLAlchemyError):
            retriever._collect_candidates(db, seeded, "查询", 10, "vector", spec, column, diag={})
        db.execute = real_execute
        assert db.execute(text("SELECT current_setting('enable_indexscan')")).scalar() == "on", (
            "兜底查询失败后 enable_indexscan 必须恢复原值"
        )
        assert db.execute(text("SELECT 1")).scalar() == 1, "兜底查询失败不能把检索事务留在 aborted"
    finally:
        db.execute = real_execute
        db.rollback()
        db.close()


# ---------- 2. 版本 < 0.8：只设 ef_search ----------

def test_low_pgvector_version_only_sets_ef_search(monkeypatch):
    """pgvector 0.6.0（云服务器）不支持 hnsw.iterative_scan / max_scan_tuples：
    下发这两个参数会报 "unrecognized configuration parameter"，所以只能设 ef_search。

    判据是同一事务里 SHOW 出来的实际值：不只看"没抛错"，还要确认 ef_search 确实生效。
    （服务端实际是 0.8.7，SHOW 得到 iterative_scan 的会话默认值 off —— 这里只断言 ef_search，
    因为"有没有发过 iterative_scan 语句"由下一条用例用记录 SQL 的方式精确判定。）
    """
    monkeypatch.setattr(retriever, "pgvector_version", lambda db: (0, 6, 0))
    db = SessionLocal()
    try:
        assert retriever._apply_hnsw_settings(db) is False, "低版本不应启用迭代扫描"
        ef = db.execute(text("SHOW hnsw.ef_search")).scalar()
        assert int(ef) == settings.RAG_HNSW_EF_SEARCH
    finally:
        db.rollback()
        db.close()


def test_low_pgvector_version_skips_iterative_statements(monkeypatch):
    """更直接的判据：记录执行过的 SQL，确认低版本下一条 iterative_scan 语句都没发。

    与上一条互补：SHOW 只能看"最终状态"，这里能看"有没有发过那条语句"。
    """
    monkeypatch.setattr(retriever, "pgvector_version", lambda db: (0, 6, 0))
    executed: list[str] = []

    class _FakeSession:
        def execute(self, clause, *args, **kwargs):
            executed.append(str(clause))
            return None

    assert retriever._apply_hnsw_settings(_FakeSession()) is False
    assert any("hnsw.ef_search" in sql for sql in executed), "ef_search 必须设置"
    assert not any("iterative_scan" in sql for sql in executed), "低版本不能发 iterative_scan"
    assert not any("max_scan_tuples" in sql for sql in executed), "低版本不能发 max_scan_tuples"


def test_high_pgvector_version_sets_all_three(monkeypatch):
    """0.8.0 起三个参数都要下发（ef_search + iterative_scan + max_scan_tuples）。"""
    monkeypatch.setattr(retriever, "pgvector_version", lambda db: (0, 8, 7))
    executed: list[str] = []

    class _FakeSession:
        def execute(self, clause, *args, **kwargs):
            executed.append(str(clause))
            return None

    assert retriever._apply_hnsw_settings(_FakeSession()) is True
    joined = " ".join(executed)
    assert f"hnsw.ef_search = {settings.RAG_HNSW_EF_SEARCH}" in joined
    assert "hnsw.iterative_scan = relaxed_order" in joined
    assert f"hnsw.max_scan_tuples = {settings.RAG_HNSW_MAX_SCAN_TUPLES}" in joined


# ---------- 3. 版本探测：失败不永久缓存、并发只探一次、在检索会话的保存点里 ----------

def _boom(db):
    raise OperationalError("SELECT extversion", {}, Exception("boom"))


def test_version_probe_failure_degrades_to_ef_search_only(monkeypatch, caplog):
    """探测失败（连不上 / 没装 vector / extversion 解析不了）不能拖垮检索：
    降级为"只设 ef_search"，并记一次 WARNING 说明降级到了什么。
    """
    monkeypatch.setattr(retriever, "_query_extversion", _boom)
    db = SessionLocal()
    try:
        with caplog.at_level("WARNING"):
            assert retriever.pgvector_version(db) is None
    finally:
        db.rollback()
        db.close()
    assert any("pgvector 版本探测失败" in r.message for r in caplog.records), "降级必须留 WARNING"

    executed: list[str] = []

    class _FakeSession:
        def execute(self, clause, *args, **kwargs):
            executed.append(str(clause))

    # 失败后的 60 秒窗口内不再探测：_apply_hnsw_settings 按"未知"处理，只设 ef_search
    assert retriever._apply_hnsw_settings(_FakeSession()) is False, "探测失败按不支持迭代扫描处理"
    assert any("hnsw.ef_search" in sql for sql in executed), "仍然要设 ef_search"
    assert not any("iterative_scan" in sql for sql in executed)


def test_version_probe_warns_once_per_failure_window(monkeypatch, caplog):
    """失败窗口内只记一次 WARNING：每次检索都刷一条同样的日志，会把真正的故障淹没。"""
    monkeypatch.setattr(retriever, "_query_extversion", _boom)
    db = SessionLocal()
    try:
        with caplog.at_level("WARNING"):
            for _ in range(3):
                assert retriever.pgvector_version(db) is None
    finally:
        db.rollback()
        db.close()
    hits = [r for r in caplog.records if "pgvector 版本探测失败" in r.message]
    assert len(hits) == 1, f"同一失败窗口只应记一次 WARNING，实际 {len(hits)} 次"


def test_probe_failure_not_cached_and_retried_after_window(monkeypatch, caplog):
    """探测失败不能永久缓存：进程生命周期内一直当作"没有迭代扫描"会让 0.8 环境静默退化。

    失败后 60 秒内不重探（按未知处理）；窗口过后下一次检索再探，成功即缓存。
    时钟可替换，用例不 sleep。每个失败窗口只打一次 WARNING。
    """
    clock = {"now": 1000.0}
    monkeypatch.setattr(retriever, "_probe_clock", lambda: clock["now"])
    calls = {"n": 0}

    def _flaky(db):
        calls["n"] += 1
        if calls["n"] in (1, 2):
            raise OperationalError("SELECT extversion", {}, Exception("boom"))
        return "0.8.7"

    monkeypatch.setattr(retriever, "_query_extversion", _flaky)
    db = SessionLocal()
    try:
        with caplog.at_level("WARNING"):
            assert retriever.pgvector_version(db) is None, "第一次探测失败"
            clock["now"] += 30
            assert retriever.pgvector_version(db) is None, "窗口内按未知处理"
            assert calls["n"] == 1, "窗口内不重探"
            clock["now"] += 31  # 越过 60 秒，进入第二次探测
            assert retriever.pgvector_version(db) is None, "第二次探测也失败"
            assert calls["n"] == 2
            clock["now"] += 10
            assert retriever.pgvector_version(db) is None
            assert calls["n"] == 2, "新的失败窗口内同样不重探"
            clock["now"] += 51  # 再越过窗口，这次成功
            assert retriever.pgvector_version(db) == (0, 8, 7)
            assert calls["n"] == 3
            assert retriever.pgvector_version(db) == (0, 8, 7)
            assert calls["n"] == 3, "成功结果要缓存，不再探测"
    finally:
        db.rollback()
        db.close()
    hits = [r for r in caplog.records if "pgvector 版本探测失败" in r.message]
    assert len(hits) == 2, f"两个失败窗口各记一次 WARNING，实际 {len(hits)} 次"


def test_concurrent_first_retrieval_probes_once(monkeypatch):
    """并发首批请求同时发现"未探测"时只能有一个真去查库：双重检查 + 锁。"""
    calls: list[int] = []
    calls_lock = threading.Lock()
    barrier = threading.Barrier(2)
    results: list = []
    errors: list = []

    def _slow(db):
        with calls_lock:
            calls.append(1)
        time.sleep(0.05)
        return "0.8.7"

    monkeypatch.setattr(retriever, "_query_extversion", _slow)

    def _worker():
        db = SessionLocal()
        try:
            barrier.wait(timeout=5)
            results.append(retriever.pgvector_version(db))
        except Exception as e:  # noqa: BLE001 - 测试里先收集再断言，避免线程异常被吞
            errors.append(e)
        finally:
            db.close()

    threads = [threading.Thread(target=_worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert not errors, f"探测线程不应报错：{errors}"
    assert len(calls) == 1, f"两个线程同时首次检索只应探测一次，实际 {len(calls)} 次"
    assert results == [(0, 8, 7), (0, 8, 7)]


def test_probe_runs_in_retrieval_session_savepoint(monkeypatch, caplog):
    """探测必须在检索自己的会话里、用保存点执行：

    - 复用同一个会话（不另开 SessionLocal 占第二条连接）；
    - 失败只回滚到保存点，检索事务照常可用 —— 以前另开会话 + 永久缓存，失败会让 0.8 环境静默退化。
    """
    seen: dict = {}

    def _boom(db):
        seen["db"] = db
        raise OperationalError("SELECT extversion", {}, Exception("boom"))

    monkeypatch.setattr(retriever, "_query_extversion", _boom)
    db = SessionLocal()
    try:
        db.execute(text("SELECT 1"))
        with caplog.at_level("WARNING"):
            assert retriever._apply_hnsw_settings(db) is False
        assert seen["db"] is db, "探测必须复用检索会话，不另开连接"
        # 同一事务没有被 abort：还能继续查，且 ef_search 已生效
        assert int(db.execute(text("SHOW hnsw.ef_search")).scalar()) == settings.RAG_HNSW_EF_SEARCH
        assert db.execute(text("SELECT 1")).scalar() == 1
    finally:
        db.rollback()
        db.close()


def test_version_parse_handles_suffix_and_garbage():
    """extversion 解析：带后缀照常解析，垃圾值返回 None（不抛异常）。"""
    assert retriever._parse_pgvector_version("0.8.7") == (0, 8, 7)
    assert retriever._parse_pgvector_version("0.8.0-beta") == (0, 8, 0)
    assert retriever._parse_pgvector_version("0.6") == (0, 6, 0)
    assert retriever._parse_pgvector_version(None) is None
    assert retriever._parse_pgvector_version("abc") is None


def test_retrieval_still_works_when_probe_fails(seeded, monkeypatch):
    """端到端：探测失败时检索照常返回结果（只是没有迭代扫描加成），不能 500 或空结果。"""
    monkeypatch.setattr(retriever, "_query_extversion", _boom)
    result = retriever.retrieve_with_stats(seeded, "查询", top_k=3, mode="vector", role="admin")
    assert result["stats"]["iterative_scan"] is False
    assert result["stats"]["vector_candidates"] > 0, "探测失败也要照常召回"


def test_stats_include_vector_candidates_and_iterative_scan(seeded, monkeypatch):
    """stats 新增 vector_candidates（向量一路实际取回行数）、iterative_scan（本次是否用迭代扫描）
    与 exact_fallback（本次精确兜底是否触发），现有字段一个不少。"""
    monkeypatch.setattr(retriever, "pgvector_version", lambda db: (0, 8, 7))
    result = retriever.retrieve_with_stats(seeded, "查询", top_k=10, mode="vector", role="admin")
    stats = result["stats"]
    assert stats["vector_candidates"] == OWN_CHUNKS
    assert stats["iterative_scan"] is True
    assert stats["exact_fallback"] is None, "迭代扫描已经补齐，不需要精确兜底"
    for key in ("query", "keywords", "candidate_count", "acl_rejected", "returned",
                "top_score", "mean_score", "lexical_hit_count", "rerank_mode", "timings",
                "kb_denied", "kb_unsearchable"):
        assert key in stats, f"现有字段 {key} 不能丢"
    assert stats["candidate_count"] == OWN_CHUNKS


def test_stats_on_denied_kb_report_zero_diagnostics(client, auth_headers, hnsw_kb):
    """无权检索时 stats 也要带这些字段（值为 0/False/None）：调用方不必按分支判断字段在不在。"""
    # 把库改成"仅 developer 可见"，再用 caller 身份检索：kb_allows 判无权
    r = client.put(f"{KB}/{hnsw_kb}/access", headers=auth_headers,
                   json={"is_public": False, "visible_roles": ["developer"]})
    assert r.status_code == 200, r.text
    result = retriever.retrieve_with_stats(hnsw_kb, "查询", top_k=3, role="caller")
    assert result["stats"]["kb_denied"] is True
    assert result["stats"]["vector_candidates"] == 0
    assert result["stats"]["iterative_scan"] is False
    assert result["stats"]["exact_fallback"] is None


# ---------- 5. 配置越界启动即报错 ----------

@pytest.mark.parametrize("value", [9, 0, -1, 1001])
def test_ef_search_out_of_range_rejected(value):
    """10～1000：越界在构造 Settings 时就报错，而不是运行时用错值静默变慢/不够数。"""
    with pytest.raises(ValidationError) as exc:
        Settings(RAG_HNSW_EF_SEARCH=value)
    assert "RAG_HNSW_EF_SEARCH" in str(exc.value)


@pytest.mark.parametrize("value", [999, 0, 1_000_001])
def test_max_scan_tuples_out_of_range_rejected(value):
    """1000～1000000：低于 1000 补不回候选，高于一百万等于放弃上限。"""
    with pytest.raises(ValidationError) as exc:
        Settings(RAG_HNSW_MAX_SCAN_TUPLES=value)
    assert "RAG_HNSW_MAX_SCAN_TUPLES" in str(exc.value)


def test_config_defaults():
    """不配时的默认值：ef_search=100（比 pgvector 默认 40 宽）、max_scan_tuples=20000。"""
    fresh = Settings()
    assert fresh.RAG_HNSW_EF_SEARCH == 100
    assert fresh.RAG_HNSW_MAX_SCAN_TUPLES == 20000


def test_env_example_documents_both_keys():
    """.env.example 必须写清含义与"不配时的行为"，否则部署时没人知道该不该动它。"""
    from pathlib import Path
    text_ = (Path(__file__).resolve().parents[1] / ".env.example").read_text(encoding="utf-8")
    assert "RAG_HNSW_EF_SEARCH" in text_
    assert "RAG_HNSW_MAX_SCAN_TUPLES" in text_
    assert "不配时" in text_
