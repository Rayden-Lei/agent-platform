import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError

from app.config import settings
from app.core.exceptions import BizError
from app.db.models import Document, DocumentChunk, EmbeddingModel, KnowledgeBase
from app.db.session import SessionLocal
from app.rag import embedding_dims
from app.rag.embeddings import embed_query
from app.rag.rerank import MODE_MODEL, extract_keywords, rerank, rerank_status
from app.services.settings_service import runtime_value

logger = logging.getLogger(__name__)

RRF_K = 60  # RRF 倒排融合常数

# 精确兜底的行数上限：1024 维一行约 4KB，2 万行约 80MB 的精确距离计算，单次约百毫秒量级；
# 更大的库在 HNSW 里本来就占候选多数，一般不会不够数。超过上限不兜底，只记一条 INFO。
_EXACT_FALLBACK_MAX_ROWS = 20000

# pgvector 扩展版本（进程内成功探测一次后缓存）。None 表示没装 pgvector 或解析不了 —— 按"不支持迭代扫描"处理。
# 探测本身要连库，所以放在模块级缓存里：每次检索都查一次 pg_extension 等于给主链路多加一次往返。
# 只缓存**成功**的探测结果：失败（连不上 / 权限不足）只记下时刻，60 秒后下一次检索再试，
# 否则一次抖动就让整个进程在 0.8 环境上静默退化成"只有 ef_search"。
_PGVECTOR_VERSION: tuple[int, ...] | None = None
_PGVECTOR_PROBE_OK = False
_PGVECTOR_PROBE_FAILED_AT: float | None = None
_PGVECTOR_PROBE_LOCK = threading.Lock()
_PGVECTOR_PROBE_RETRY_SECONDS = 60.0
_PGVECTOR_VERSION_RE = re.compile(r"^\s*(\d+)(?:\.(\d+))?(?:\.(\d+))?")

# 可替换的时钟：单测要验证"60 秒窗口后重探"又不真的 sleep。
_probe_clock = time.monotonic

# 迭代扫描从 0.8.0 起才有（hnsw.iterative_scan / hnsw.max_scan_tuples）；
# 0.6/0.7 只有 hnsw.ef_search，下发这两个参数会直接报"unrecognized configuration parameter"。
ITERATIVE_SCAN_MIN_VERSION = (0, 8, 0)


def _parse_pgvector_version(raw) -> tuple[int, ...] | None:
    """extversion 字符串 → 整数元组（"0.8.7" → (0, 8, 7)）；解析不了返回 None。

    只认开头的数字段：真实版本可能带后缀（"0.8.0-beta"），后缀不影响能力判断。
    """
    if not raw:
        return None
    matched = _PGVECTOR_VERSION_RE.match(str(raw))
    if not matched:
        return None
    return tuple(int(part) if part is not None else 0 for part in matched.groups())


def _query_extversion(db) -> str | None:
    """在给定的会话里查一次 pgvector 的 extversion；没装 vector 扩展时返回 None。

    单独成函数是为了让"探测失败"能被单测精确替换（只换这一个调用，不换整个会话）。
    必须在调用方的保存点里执行：失败只回滚到保存点，不能把检索事务变成 aborted。
    """
    return db.execute(text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")).scalar()


def pgvector_version(db) -> tuple[int, ...] | None:
    """本实例 pgvector 扩展版本；未探测成功（失败窗口内 / 没装 / 解析不了）返回 None。

    调用方按"不支持迭代扫描"处理，只设 hnsw.ef_search —— 精确兜底与版本无关，仍然会生效。

    为什么用检索自己的会话 + 保存点：另开 SessionLocal 要多占一条连接（对话主链路按库并发检索，
    连接数是硬成本），而且探测失败会让当前事务进入 aborted，随后的向量查询跟着报错；
    在保存点里执行则失败只回滚这一小段，检索照常继续。

    缓存策略：成功（查询成功，包括"没装 pgvector"）永久缓存；失败不缓存，只记下时刻，
    60 秒内按"未知"处理、不重探，窗口过后下一次检索再试。WARNING 每个失败窗口只打一次 ——
    每次检索都刷一条同样的日志，等于把真正的故障淹没。
    """
    global _PGVECTOR_VERSION, _PGVECTOR_PROBE_OK, _PGVECTOR_PROBE_FAILED_AT
    if _PGVECTOR_PROBE_OK:
        return _PGVECTOR_VERSION
    with _PGVECTOR_PROBE_LOCK:
        # 双重检查：并发首批请求里后到的线程等锁时，前一个可能已经探测成功。
        if _PGVECTOR_PROBE_OK:
            return _PGVECTOR_VERSION
        now = _probe_clock()
        if _PGVECTOR_PROBE_FAILED_AT is not None and now - _PGVECTOR_PROBE_FAILED_AT < _PGVECTOR_PROBE_RETRY_SECONDS:
            return None
        try:
            with db.begin_nested():
                raw = _query_extversion(db)
        except SQLAlchemyError as e:
            _PGVECTOR_PROBE_FAILED_AT = now
            logger.warning("pgvector 版本探测失败，按不支持迭代扫描处理（本次只设 hnsw.ef_search）：%s", e)
            return None
        _PGVECTOR_VERSION = _parse_pgvector_version(raw)
        _PGVECTOR_PROBE_OK = True
        _PGVECTOR_PROBE_FAILED_AT = None
        if _PGVECTOR_VERSION is None:
            logger.warning("pgvector 版本无法解析（extversion=%r），按不支持迭代扫描处理：只设 hnsw.ef_search", raw)
        return _PGVECTOR_VERSION


def _apply_hnsw_settings(db) -> bool:
    """在检索所在事务里设置 HNSW 扫描参数，返回本次是否启用了迭代扫描。

    SET LOCAL 只影响当前事务，事务结束自动失效 —— 不能用不带 LOCAL 的 SET：
    连接会回到连接池被别的请求复用，参数会泄漏出去。

    数值直接拼进 SQL 是因为 SET 不支持绑定参数；值只来自已校验范围的配置（config.py 的
    field_validator），不来自请求，int() 再拼一遍是防止别处 monkeypatch 塞进字符串。
    """
    db.execute(text(f"SET LOCAL hnsw.ef_search = {int(settings.RAG_HNSW_EF_SEARCH)}"))
    version = pgvector_version(db)
    if version is None or version < ITERATIVE_SCAN_MIN_VERSION:
        return False
    db.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
    db.execute(text(f"SET LOCAL hnsw.max_scan_tuples = {int(settings.RAG_HNSW_MAX_SCAN_TUPLES)}"))
    return True


def kb_allows(role: str | None, kb: KnowledgeBase | None, kb_scope: list | None = None) -> bool:
    """知识库级鉴权（第一道闸门，召回之前）：admin 可见全部；其他角色只能检索公开库，或 visible_roles 含该角色的库。

    读的是 knowledge_bases 行的当前值。切片 meta 里的 is_public / visible_roles 是入库时的快照，改权限后不回写，
    拿它鉴权会让改权限对存量切片不生效（2026-09-25 之前就是这样），现在只留作审计。库不存在视为无权。
    管理面的 kb_service.visible_kb_filter 是同一规则的 SQL 写法；知识库详情的"各身份能否检索"直接调本函数（docs/15 KB-01）。

    kb_scope 不为 None 表示 API Key 发起的检索（docs/15 3.7.1，D-07 / D-09）：只放行公开库，以及在 Key 的 kb_ids 内、
    且归属人当前角色可见的库。不因归属人是 admin 就放行受限库——否则 admin 给智能体建一个 Key，智能体绑定的
    "仅管理员可见"库就对 Key 背后的所有终端用户开放了。

    role 为 None 表示匿名访客（分享出去的访客会话就是这样调的）：既不是 admin 也没有角色，
    只能命中公开库；kb 为 None 表示库不存在，按无权处理。
    """
    if kb is None:
        return False
    if kb_scope is not None:
        return bool(kb.is_public) or (kb.id in kb_scope and kb_allows(role, kb))
    if role == "admin":
        return True
    return bool(kb.is_public) or (bool(role) and role in (kb.visible_roles or []))


class KBUnsearchable(Exception):
    """知识库当前无法检索：绑定的向量模型缺失 / 停用 / 维度不受支持。

    为什么是异常而不是"退回全局配置"（2026-11-15 改）：切片向量是**库绑定的那个模型**产的，
    查询向量必须来自同一个模型，余弦距离才有意义。以前退回全局 .env 配置在"全局维度恰好等于
    库维度"时是碰巧对的，支持多维度之后这种巧合不再成立 —— 1024 维的库拿 768 维的查询向量去比，
    pgvector 直接报维度不匹配；更糟的是维度相同但模型不同时，会安静地返回一堆垃圾结果。
    检索是对话主链路，所以这里仍不抛到用户面前：由调用方捕获后把该库当"无结果"处理并记日志，
    与其他库的结果互不影响（runtime.retrieval.retrieve_all 是按 (库, 查询) 并发调用的）。
    """


def unsearchable_reason(kb_name: str, embedding_model_id: int | None, model: EmbeddingModel | None) -> str | None:
    """知识库当前无法检索的原因；可检索时返回 None。

    三个前置条件缺一不可：模型行还在、模型是启用的、维度在支持集合里。
    维度不在支持集合里意味着切片表没有对应的列，任何查询都无从下手。

    为什么是纯函数、参数用标量而不是 KnowledgeBase 行：系统状态页要一次列出**所有**不可检索的库，
    那是"一次查询取回 knowledge_bases + embedding_models，再逐行判断"，不能逐库 db.get（06 第 1 节禁循环内 IO）。
    检索路径（_kb_vector）与状态页共用本函数，判断规则只有这一处，不会出现
    "检索认为不可用、状态页认为正常"这种对不上的情况。
    """
    if model is None:
        return f"知识库「{kb_name}」绑定的向量模型不存在（id={embedding_model_id}），请重新配置"
    if not model.is_enabled:
        return f"知识库「{kb_name}」绑定的向量模型「{model.name}」已停用"
    if not embedding_dims.is_supported(model.dim):
        return f"知识库「{kb_name}」的向量模型维度 {model.dim} 不受支持（可选 {list(embedding_dims.SUPPORTED_DIMS)}）"
    return None


def _kb_vector(db, kb: KnowledgeBase) -> tuple:
    """知识库当前该用的 (向量模型配置, 维度列)；不满足检索条件时抛 KBUnsearchable。

    三个前置条件见 unsearchable_reason（判断规则与系统状态页共用那一处）。
    模型行只取一次（先判断、再由同一行建 spec）：检索是对话主链路，不能为了一次判断多打一次远程库。
    """
    from app.rag.embeddings import spec_from_row

    model = db.get(EmbeddingModel, kb.embedding_model_id) if kb.embedding_model_id else None
    reason = unsearchable_reason(kb.name, kb.embedding_model_id, model)
    if reason:
        raise KBUnsearchable(f"知识库 {kb.id} 不可检索：{reason}")
    try:
        # 解密失败（库换过 AES_KEY）也按"不可检索"处理：检索主链路上抛 BizError 会让对话 500、
        # 工作流节点 failed，而这个库本来就只是"这一路召回不可用"。
        spec = spec_from_row(model)
    except BizError as e:
        raise KBUnsearchable(f"知识库 {kb.id} 不可检索：{e}") from e
    return spec, embedding_dims.orm_column(spec.dim)


def _authorize(role: str | None, kb: KnowledgeBase, chunk, kb_scope: list | None = None) -> bool:
    """逐条鉴权（第二道闸门，重排之后）：切片必须属于本次鉴权通过的那个库，且该库对角色（与 Key 的范围）可见。

    与 kb_allows 同一口径（06 第 8 节：两道闸门语义一致）；召回层万一混进别的库的切片，在这里拦下。
    """
    return chunk.kb_id == kb.id and kb_allows(role, kb, kb_scope)


def _rrf_fuse(candidates: dict) -> None:
    """RRF 倒排融合：向量排名 + 关键词排名 → RRF score（替代简单加权）。"""
    for c in candidates.values():
        rrf = 0.0
        if c.get("vector_rank"):
            rrf += 1.0 / (RRF_K + c["vector_rank"])
        if c.get("keyword_rank"):
            rrf += 1.0 / (RRF_K + c["keyword_rank"])
        c["score"] = round(rrf, 6)


def _count_kb_rows(db, conds) -> int:
    """按与向量查询完全相同的 WHERE 数本库符合条件的行数（精确 COUNT，不走 HNSW）。

    只用来判断"HNSW 到底漏没漏"：COUNT 等于已返回行数说明没漏（库本来就少 / 索引已经给全），
    不该再跑一次精确查询。
    """
    return db.execute(select(func.count()).select_from(DocumentChunk).where(*conds)).scalar() or 0


def _run_exact_vector_query(db, stmt) -> list:
    """关掉索引扫描，在同一个事务里重跑同一条向量查询（精确距离排序）。

    HNSW 不支持位图扫描：enable_indexscan=off 后规划器只能走 kb_id 等普通索引的位图扫描
    （或顺序扫描）+ 精确距离排序，过滤条件在排序之前生效，不会因为"候选先被别的库占满"而漏行。

    必须在 finally 里恢复原值：SET LOCAL 活到事务结束，不恢复的话同一事务里后面的关键词召回
    也被关掉索引扫描。查询失败时也一样要恢复 —— 所以查询本身包在保存点里：真实数据库错误会
    把整个事务置为 aborted，不先回滚到保存点，恢复语句自己就会报 InFailedSqlTransaction。
    """
    previous = db.execute(text("SELECT current_setting('enable_indexscan')")).scalar()
    try:
        db.execute(text("SELECT set_config('enable_indexscan', 'off', true)"))
        with db.begin_nested():
            return db.execute(stmt).all()
    finally:
        db.execute(text("SELECT set_config('enable_indexscan', :previous, true)"), {"previous": previous})


def _collect_candidates(db, kb_id: int, query: str, top_k: int, mode: str, spec, column,
                        timings: dict | None = None, diag: dict | None = None) -> list:
    """召回候选池：向量 + 关键词两路召回，保留各自排名，RRF 倒排融合。

    spec 是知识库绑定的向量模型配置，column 是它维度对应的切片列（embedding_dims.orm_column）：
    查询向量必须与切片向量同一个模型、同一个维度列产出，否则余弦距离没有意义
    （不同模型的向量空间不可比；不同维度的列在 pgvector 里根本算不了距离）。

    mode="vector" 时跳过关键词召回，只走向量一路；其余取值（hybrid）两路都走。
    调用前必须已过 kb_allows：无权的库根本不进这里，连查询向量化都不做。

    diag 不为 None 时回填本次向量一路的诊断值（vector_candidates / iterative_scan / exact_fallback），
    供 retrieve_with_stats 透出。为什么不塞进 timings：timings 是"各阶段耗时（毫秒）"，
    把计数混进去会让调用方分不清哪个能当耗时读。
    """
    timings = timings if timings is not None else {}
    started = time.perf_counter()
    vec = embed_query(query, spec)
    timings["embed_ms"] = int((time.perf_counter() - started) * 1000)
    candidates: dict = {}

    # 停用的文档整篇不参与检索（docs/15 KB-04）：先一次查出本库停用文档的 id，再以 NOT IN 过滤，
    # 不在向量扫描里 join documents —— 那是检索主链路上最重的一条查询，join 会改变执行计划与索引选择。
    # 每次检索只多这一条很小的查询（按 kb_id 索引，通常 0 行）。
    disabled_docs = [doc_id for (doc_id,) in db.query(Document.id).filter(
        Document.kb_id == kb_id, Document.is_enabled.is_(False))]

    # 1. 向量召回（保留排名）
    # 只在库自己维度那一列上算距离，并要求该列非空：一行只有一列有值，别的维度列是 NULL，
    # 不过滤会把这些"没有本维度向量"的行按 NULL 距离排进来，变成一堆与查询无关的垃圾结果。
    #
    # 停用的切片与停用文档的切片也放进同一个 WHERE —— 但**不能**指望"LIMIT 之前过滤就不会不够数"
    # （2026-12-07 更正，docs/15 KB-10）：HNSW 索引只按"该维度列非空"建、不含 kb_id，
    # 扫描时先按 ef_search 取近似近邻、再套 WHERE 逐行判掉。别的库切片多、本库切片少时，
    # 这 ef_search 个候选里本库的行不够，返回条数就少于 LIMIT，极端情况下一条都没有 ——
    # 小库在大实例里"检索不到"，且不报错。对策：
    #   - 所有版本：把 hnsw.ef_search 提到配置值（默认 100，pgvector 默认只有 40），候选池更宽；
    #   - pgvector ≥ 0.8：再开 hnsw.iterative_scan=relaxed_order，过滤耗尽候选时继续往图里扫，
    #     直到凑够 LIMIT 或到达 hnsw.max_scan_tuples 上限；
    #   - 以上两条仍不够数时（取回行数 < LIMIT 且 COUNT 证明确实漏了）：在上限内关掉索引扫描
    #     重跑一次精确查询。ef_search 上限只有 1000、迭代扫描也有 max_scan_tuples，大实例里
    #     必然有补不齐的时候；精确兜底与 pgvector 版本无关，0.6 云服务器也靠它补齐。
    # 3072 维没有 ANN 索引，走顺序扫描，结果本来就是精确的：COUNT 等于返回数，不会触发重跑。
    iterative_scan = _apply_hnsw_settings(db)
    dist = column.cosine_distance(vec)
    conds = [DocumentChunk.kb_id == kb_id, column.is_not(None), DocumentChunk.is_enabled.is_(True)]
    if disabled_docs:
        conds.append(DocumentChunk.doc_id.not_in(disabled_docs))
    limit = top_k * 3
    stmt = (select(DocumentChunk, dist)
            .options(*embedding_dims.defer_options())
            .where(*conds)
            .order_by(dist).limit(limit))
    started = time.perf_counter()
    vector_rows = db.execute(stmt).all()
    exact_fallback = None
    if len(vector_rows) < limit:
        total = _count_kb_rows(db, conds)
        if total > len(vector_rows):
            if total <= _EXACT_FALLBACK_MAX_ROWS:
                exact_rows = _run_exact_vector_query(db, stmt)
                exact_fallback = "used"
                if len(exact_rows) > len(vector_rows):
                    vector_rows = exact_rows
            else:
                exact_fallback = "skipped_too_large"
                logger.info("向量召回精确兜底跳过：kb_id=%s 符合条件的行数 %s 超过上限 %s（HNSW 已返回 %s 条）",
                            kb_id, total, _EXACT_FALLBACK_MAX_ROWS, len(vector_rows))
    timings["vector_ms"] = int((time.perf_counter() - started) * 1000)
    # relaxed_order 下 HNSW 允许"大致有序"地吐行（它按批返回、每批内部有序，批间可能倒挂），
    # 不重排的话 vector_rank 会按错误的距离顺序编号，RRF 融合出来的排名就不可信。
    # 距离已在 SQL 里算好，这里只按它做一次内存排序，代价是 O(n log n)、n 最多 top_k*3。
    vector_rows = sorted(vector_rows, key=lambda row: row[1])
    if diag is not None:
        diag["vector_candidates"] = len(vector_rows)
        diag["iterative_scan"] = iterative_scan
        # "used"：本次真的重跑了精确查询；"skipped_too_large"：确实漏了但库太大，按上限跳过；
        # None：没触发（HNSW 已经给全，或库本来就少于请求数）
        diag["exact_fallback"] = exact_fallback
    for rank, (chunk, distance) in enumerate(vector_rows, start=1):
        candidates[chunk.id] = {
            "chunk": chunk,
            "content": chunk.content,
            "vector_score": 1 - float(distance),
            "keyword_score": 0.0,
            "vector_rank": rank,
            "keyword_rank": 0,
            "matched": set(),
        }

    # 2. 关键词召回（多关键词并发检索）
    keywords = extract_keywords(query)
    started = time.perf_counter()
    if mode != "vector" and keywords:
        def _search(kw: str):
            db2 = SessionLocal()
            try:
                # 关键词召回也要按维度列过滤：一行只有"入库时那个维度"的列有值，
                # 本库维度列是 NULL 的切片说明它不是用本库当前的模型向量化的（存量迁移遗留 /
                # 换过模型还没重建），不属于本库的检索空间。只过滤向量一路的话，
                # 这类切片会从关键词一路混进结果，用户看到的是"向量分 0 却排在结果里"的垃圾命中。
                conds = [DocumentChunk.kb_id == kb_id, column.is_not(None),
                         DocumentChunk.is_enabled.is_(True),
                         DocumentChunk.content.ilike(f"%{kw}%")]
                if disabled_docs:
                    conds.append(DocumentChunk.doc_id.not_in(disabled_docs))
                # 候选只用来拼关键词命中，向量列一条都不加载（一条 1536 维 6KB，上百条候选在远程库上是纯浪费）
                stmt = select(DocumentChunk).options(*embedding_dims.defer_options()).where(*conds).limit(top_k * 2)
                return [(chunk.id, chunk, kw) for chunk in db2.execute(stmt).scalars()]
            finally:
                db2.close()

        with ThreadPoolExecutor(max_workers=min(8, len(keywords))) as ex:
            for hits in ex.map(_search, keywords):
                for cid, chunk, kw in hits:
                    if cid not in candidates:
                        candidates[cid] = {
                            "chunk": chunk,
                            "content": chunk.content,
                            "vector_score": 0.0,
                            "keyword_score": 0.0,
                            "vector_rank": 0,
                            "keyword_rank": 0,
                            "matched": set(),
                        }
                    candidates[cid]["matched"].add(kw)
                    candidates[cid]["keyword_score"] = len(candidates[cid]["matched"])

        # 关键词排名：按命中关键词数量降序
        kw_sorted = sorted(candidates.values(), key=lambda c: -c["keyword_score"])
        for rank, c in enumerate(kw_sorted, start=1):
            if c["keyword_score"] > 0:
                c["keyword_rank"] = rank

    timings["keyword_ms"] = int((time.perf_counter() - started) * 1000)
    timings["keyword_count"] = len(keywords)
    _rrf_fuse(candidates)
    return list(candidates.values())


def _prune(ranked: list, min_score: float = 0.01, gap_ratio: float = 0.35) -> list:
    """重排后淘汰无关块：低于绝对阈值，或与 top1 差距过大（相对阈值）的丢弃。

    保证送入 LLM 的只有强相关块，无关内容不会污染大模型判断。
    """
    if not ranked:
        return ranked
    top = ranked[0].get("score", 0.0) or 0.0
    kept = []
    for c in ranked:
        s = c.get("score", 0.0) or 0.0
        if s >= min_score and (top <= 0 or s >= top * gap_ratio):
            kept.append(c)
    return kept


def _format_items(db, ranked: list, top_k: int, enriched: bool = False) -> list:
    """把重排后的候选组装成对外返回结构（content/score/chunk_id/doc_id/doc_name/meta）。

    enriched=True 时附加向量分/关键词分与命中关键词，供评测与调试接口使用。
    """
    items = []
    top = ranked[:top_k]
    # 文档名一次 IN 查询装配，不逐条 db.get（远程库上每次往返几十毫秒）
    doc_ids = {c["chunk"].doc_id for c in top}
    doc_names = {d.id: d.name for d in db.execute(select(Document).where(Document.id.in_(doc_ids))).scalars()} if doc_ids else {}
    for c in top:
        chunk = c["chunk"]
        item = {
            "content": chunk.content,  # 完整文本块，不截断
            "score": c["score"],
            "chunk_id": chunk.id,
            "doc_id": chunk.doc_id,
            "doc_name": doc_names.get(chunk.doc_id, ""),
            "meta": chunk.meta or {},
            "rerank_mode": c.get("rerank_mode"),
            "rerank_score": c.get("rerank_score"),
        }
        if enriched:
            item["vector_score"] = round(c.get("vector_score", 0.0), 4)
            item["keyword_score"] = round(c.get("keyword_score", 0.0), 4)
            item["matched_keywords"] = sorted(c.get("matched", set()))
        items.append(item)
    return items


def _dedupe(ranked: list) -> list:
    """内容完全相同的切片只保留分数最高的一条：表格数据里同一药品会以不同批准文号重复出现，
    原样返回会让引用的 top_k 被三条一模一样的文本占满（2026-09-06 药品说明书导入后发现）。"""
    seen: set = set()
    kept = []
    for c in ranked:
        key = (c.get("content") or "").strip()
        if key in seen:
            continue
        seen.add(key)
        kept.append(c)
    return kept


def _rank_and_authorize(query: str, candidates: list, role: str | None, kb: KnowledgeBase | None, keywords: list | None = None, kb_scope: list | None = None) -> tuple[list, int]:
    """重排 + 淘汰 + 逐条鉴权：返回 (有权重排结果, 鉴权剔除数)。

    模型重排的分数分布与词法完全不同（相关 ≈ 0.99、无关 ≈ 0），淘汰阈值按重排模式分别取配置。
    """
    ranked = rerank(query, candidates, keywords=keywords)
    if ranked and ranked[0].get("rerank_mode") == MODE_MODEL:
        ranked = _prune(ranked, min_score=runtime_value("rerank_min_score"), gap_ratio=runtime_value("rerank_gap_ratio"))
    else:
        ranked = _prune(ranked)
    ranked = _dedupe(ranked)
    # kb 为 None 时一条都不放行：库不存在，切片也就谈不上属于它。
    if kb is None:
        return [], len(ranked)
    kept, rejected = [], 0
    for c in ranked:
        if _authorize(role, kb, c.get("chunk"), kb_scope):
            kept.append(c)
        else:
            rejected += 1
    return kept, rejected


def default_top_k() -> int:
    """系统参数里的每库召回条数（页面「系统参数」可改）。

    给 runtime / workflow 这类不能直接导入 services 的调用方用（docs/06 第 1 节）：多库合并时要按它截断。
    """
    return runtime_value("rag_top_k")


def retrieve(kb_id: int, query: str, top_k: int | None = None, mode: str = "hybrid", role: str | None = None, kb_scope: list | None = None) -> list:
    """RRF 融合召回 + 重排淘汰 + 权限过滤，返回完整文本块（content/score/doc_id/doc_name/meta）。kb_scope 见 kb_allows。"""
    top_k = top_k or runtime_value("rag_top_k")
    db = SessionLocal()
    try:
        kb = db.get(KnowledgeBase, kb_id)
        if not kb_allows(role, kb, kb_scope):
            return []
        try:
            spec, column = _kb_vector(db, kb)
        except KBUnsearchable as e:
            # 该库不参与本次检索：返回空而不是拿错向量空间的模型硬查（见 KBUnsearchable）
            logger.warning("跳过检索：%s", e)
            return []
        candidates = _collect_candidates(db, kb_id, query, top_k, mode, spec, column)
        ranked, _ = _rank_and_authorize(query, candidates, role, kb, kb_scope=kb_scope)
        return _format_items(db, ranked, top_k, enriched=False)
    finally:
        db.close()


def retrieve_with_stats(kb_id: int, query: str, top_k: int | None = None, mode: str = "hybrid", role: str | None = None, kb_scope: list | None = None) -> dict:
    """检索 + 召回质量统计（含 RRF、淘汰、鉴权剔除数），供评测 / 调试 / 对话使用。kb_scope 见 kb_allows（API Key 对话才传）。"""
    top_k = top_k or runtime_value("rag_top_k")
    db = SessionLocal()
    try:
        kb = db.get(KnowledgeBase, kb_id)
        if not kb_allows(role, kb, kb_scope):
            # 无权检索这个库：不召回、不做查询向量化；kb_denied 让评测页与调用方能区分"没命中"和"没权限"
            return {"items": [], "stats": {
                "query": query, "keywords": [], "candidate_count": 0, "acl_rejected": 0, "returned": 0,
                "top_score": 0.0, "mean_score": 0.0, "lexical_hit_count": 0, "rerank_mode": None, "timings": {},
                "vector_candidates": 0, "iterative_scan": False, "exact_fallback": None, "kb_denied": True,
            }}
        try:
            spec, column = _kb_vector(db, kb)
        except KBUnsearchable as e:
            # 与 retrieve 同口径，但要额外告诉调用方原因：评测页要能区分"没命中"与"库配置坏了"
            logger.warning("跳过检索：%s", e)
            return {"items": [], "stats": {
                "query": query, "keywords": [], "candidate_count": 0, "acl_rejected": 0, "returned": 0,
                "top_score": 0.0, "mean_score": 0.0, "lexical_hit_count": 0, "rerank_mode": None, "timings": {},
                "vector_candidates": 0, "iterative_scan": False, "exact_fallback": None,
                "kb_denied": False, "kb_unsearchable": str(e),
            }}
        timings: dict = {}
        diag: dict = {}
        candidates = _collect_candidates(db, kb_id, query, top_k, mode, spec, column, timings=timings, diag=diag)
        keywords = extract_keywords(query)
        started = time.perf_counter()
        ranked, rejected = _rank_and_authorize(query, candidates, role, kb, keywords=keywords, kb_scope=kb_scope)
        timings["rerank_ms"] = int((time.perf_counter() - started) * 1000)
        items = _format_items(db, ranked, top_k, enriched=True)
        scores = [c["score"] for c in ranked[:top_k]]
        stats = {
            "query": query,
            "keywords": keywords,
            "candidate_count": len(candidates),
            "acl_rejected": rejected,
            "returned": len(items),
            "top_score": round(max(scores), 4) if scores else 0.0,
            "mean_score": round(sum(scores) / len(scores), 4) if scores else 0.0,
            "lexical_hit_count": sum(1 for c in ranked[:top_k] if c.get("matched_keywords")),
            # 本次实际用的重排后端；全部被淘汰时也要能看出走的是模型还是词法，没有候选才是 None
            "rerank_mode": (rerank_status()["mode"] if candidates else None),
            # 各阶段耗时（毫秒）：评测页据此看慢在哪一段
            "timings": timings,
            # 向量一路实际取回的行数：与本库实际切片数对比就能看出 HNSW 过滤是否吃掉了候选
            "vector_candidates": diag.get("vector_candidates", 0),
            # 本次是否启用了 pgvector ≥ 0.8 的迭代扫描（< 0.8 或探测失败时为 False，只设了 ef_search）
            "iterative_scan": bool(diag.get("iterative_scan", False)),
            # 精确兜底：used / skipped_too_large / None（没触发）；没走向量一路的分支为 None
            "exact_fallback": diag.get("exact_fallback"),
            "kb_denied": False,
            "kb_unsearchable": None,
        }
        return {"items": items, "stats": stats}
    finally:
        db.close()
