import json
import logging
import re
import unicodedata
import uuid
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone

from sqlalchemy import ColumnElement, Integer, and_, case, cast, exists, false, func, or_, true
from sqlalchemy.orm import Session

from app.config import settings
from app.core.audit import record_audit
from app.core.csv_export import CSV_BOM, csv_line
from app.core.exceptions import BizError
from app.core.pagination import PageParams, SortParams, apply_sort, paginate
from app.db.session import SessionLocal, rows_to_dict
from app.db.models import Agent, AgentVersion, AuditLog, Document, DocumentChunk, EmbeddingModel, KnowledgeBase, User
from app.rag import embedding_dims
from app.rag.embeddings import MODE_HASH
from app.rag.minio_client import download_file, iter_object, remove_object, stat_object, upload_file, upload_path
from app.rag.retriever import kb_allows, retrieve, retrieve_with_stats

logger = logging.getLogger(__name__)

SORTABLE = {"id": KnowledgeBase.id, "name": KnowledgeBase.name, "updated_at": KnowledgeBase.updated_at}
DOC_SORTABLE = {"id": Document.id, "name": Document.name, "status": Document.status, "chunk_count": Document.chunk_count, "created_at": Document.created_at}
DOC_STATUSES = ("pending", "uploading", "parsing", "chunking", "ready", "failed")
# 允许上传的扩展名：与 rag/parser.parse_document 能解析的一致（docs/15 KB-03，2026-09-29 前不校验）
UPLOAD_EXTENSIONS = ("txt", "md", "markdown", "pdf", "docx", "csv", "xlsx", "png", "jpg", "jpeg", "webp", "bmp")
FILENAME_MAX_CHARS = 200
# 原文件下载的 Content-Type：按扩展名给，浏览器 / 下载器据此决定怎么打开；未知类型退回二进制流
DOCUMENT_MEDIA_TYPES = {
    "txt": "text/plain; charset=utf-8",
    "md": "text/markdown; charset=utf-8",
    "markdown": "text/markdown; charset=utf-8",
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "csv": "text/csv; charset=utf-8",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "webp": "image/webp",
    "bmp": "image/bmp",
}
# 访问权限页签逐个说明"谁能检索"的身份；None 是匿名访客（1C 的分享链接，检索时 role 为空）
ACCESS_ROLES = {"admin": "admin", "developer": "developer", "caller": "caller", "anonymous": None}
ACCESS_LOG_ACTIONS = ("create", "update_access")

# ---------- 知识库导出（docs/15 KB-16）：把一个库的全部切片导出成 CSV / JSONL ----------
#
# 导出格式只有 csv 与 jsonl 两种（URL 的 format 参数），别的值 422：格式错了还静默给一份 CSV，
# 用户拿到的是格式不对的文件、还得自己再转一次，不如直接拒。
EXPORT_FORMATS = ("csv", "jsonl")
# 每次查询取多少行。切片最多的库有十几万片，一次全读进内存会把它撑爆；
# yield_per 分批取，内存占用与库大小无关。
EXPORT_BATCH = 1000
# CSV 的列头。切片序号那一列取的是切片 meta 里入库时记的 "index"（见 _chunk_index_expr），
# 不是切片表上的列 —— 那张表没有序号列，序号写在 meta 里。
# 最后两列是人工干预新增的启停与来源（docs/15 KB-04）：导出是全量备份，停用的切片也在里面，
# 值用 true / false 与 parsed / manual 稳定代码，不随界面文案变。
EXPORT_HEADERS = ("doc_id", "doc_name", "chunk_index", "content", "meta", "启用", "来源")


def visible_kb_filter(role: str | None):
    """管理面的知识库可见性（docs/15 KB-01）：与检索闸门 retriever.kb_allows 同一口径 —— admin 全部；
    其他角色为公开库，或 visible_roles 含本角色。列表、详情、文档、切片、上传、检索、批量统一套用，不可见一律 404。"""
    if role == "admin":
        return true()
    # 标成 ColumnElement[bool]：is_() 返回 BinaryExpression、contains() 返回更宽的 ColumnElement，
    # 不标的话列表会被推成 list[BinaryExpression[bool]]，append 后者就报类型不符。
    conditions: list[ColumnElement[bool]] = [KnowledgeBase.is_public.is_(True)]
    if role:
        conditions.append(KnowledgeBase.visible_roles.contains([role]))
    return or_(*conditions)


def _check_not_shut_out(role: str, is_public: bool, visible_roles: list) -> None:
    """非 admin 保存的权限必须仍包含自己（docs/15 KB-01）：否则一保存自己就看不到这个库、也改不回来。"""
    if role != "admin" and not is_public and role not in (visible_roles or []):
        raise BizError(400, "不能把自己的角色排除在可见范围外：保存后你将无法再看到、也改不回这个知识库")


def _policy(is_public: bool, visible_roles: list | None) -> dict:
    return {"is_public": bool(is_public), "visible_roles": list(visible_roles or [])}


def _kb_dict(k: KnowledgeBase, stats: dict | None = None, creator: str | None = None, model: dict | None = None) -> dict:
    """知识库行 → 对外字典（含权限、向量模型、文档 / 切片统计、创建人）。

    model 是绑定的向量模型快照 {id, name, model_name, dim}：前端不用再查一次就能显示
    "用的是哪个模型"，也避免列表页 N+1。行缺失（被删）时给 None，前端显示"模型已删除"。
    """
    return {
        "id": k.id, "name": k.name, "description": k.description,
        "embedding_model_id": k.embedding_model_id, "embedding_model": model,
        "chunk_size": k.chunk_size, "chunk_overlap": k.chunk_overlap,
        "is_public": k.is_public, "visible_roles": k.visible_roles, "policy_version": k.policy_version,
        "created_by": k.created_by, "created_by_username": creator,
        "created_at": k.created_at.isoformat() if k.created_at else None,
        "updated_at": k.updated_at.isoformat() if k.updated_at else None,
        **(stats or _empty_stats()),
    }


def _empty_stats() -> dict:
    return {"document_count": 0, "ready_count": 0, "failed_count": 0, "processing_count": 0, "pending": 0,
            "chunk_count": 0, "token_count": 0}


def _stats_by_kb(db: Session, kb_ids: set[int]) -> dict[int, dict]:
    """一批知识库的文档状态计数与切片数 / token 数：两条分组查询，不逐库查。"""
    if not kb_ids:
        return {}
    doc_rows = (
        db.query(
            Document.kb_id, func.count(Document.id),
            func.sum(case((Document.status == "ready", 1), else_=0)),
            func.sum(case((Document.status == "failed", 1), else_=0)),
            func.sum(case((Document.status.in_(("uploading", "parsing", "chunking")), 1), else_=0)),
            func.sum(case((Document.status == "pending", 1), else_=0)),
        ).filter(Document.kb_id.in_(kb_ids)).group_by(Document.kb_id).all()
    )
    chunk_rows = db.query(DocumentChunk.kb_id, func.count(DocumentChunk.id), func.coalesce(func.sum(DocumentChunk.token_count), 0)).filter(DocumentChunk.kb_id.in_(kb_ids)).group_by(DocumentChunk.kb_id).all()
    stats = {kb_id: _empty_stats() for kb_id in kb_ids}
    for kb_id, total, ready, failed, processing, pending in doc_rows:
        stats[kb_id].update(document_count=int(total), ready_count=int(ready or 0), failed_count=int(failed or 0),
                            processing_count=int(processing or 0), pending=int(pending or 0))
    for kb_id, chunks, tokens in chunk_rows:
        stats[kb_id].update(chunk_count=int(chunks), token_count=int(tokens or 0))
    return stats


def _models_by_id(db: Session, rows: list) -> dict[int, dict]:
    """一批知识库绑定的向量模型：一次 IN 查询装配，不逐个 db.get（列表页每行都查会成 N+1）。"""
    ids = {k.embedding_model_id for k in rows if k.embedding_model_id}
    if not ids:
        return {}
    found = db.query(EmbeddingModel).filter(EmbeddingModel.id.in_(ids)).all()
    return {m.id: {"id": m.id, "name": m.name, "model_name": m.model_name, "dim": m.dim} for m in found}


def _serialize(db: Session, rows: list) -> list[dict]:
    stats = _stats_by_kb(db, {k.id for k in rows})
    creator_ids = {k.created_by for k in rows if k.created_by}
    creators = rows_to_dict(db.query(User.id, User.username).filter(User.id.in_(creator_ids)).all()) if creator_ids else {}
    models = _models_by_id(db, rows)
    return [_kb_dict(k, stats.get(k.id), creators.get(k.created_by), models.get(k.embedding_model_id)) for k in rows]


def list_kbs(db: Session, user: User, params: PageParams, q: str | None = None, is_public: bool | None = None, sort: SortParams | None = None,
             ids: list[int] | None = None) -> dict:
    """分页列出当前用户可见的知识库：q 名称模糊，可按公开 / 受限、主键清单（ids，下拉补取已选中的条目）过滤，
    白名单排序；附文档与切片统计。"""
    query = db.query(KnowledgeBase).filter(visible_kb_filter(user.role))
    if ids is not None:
        query = query.filter(KnowledgeBase.id.in_(ids))
    if q:
        query = query.filter(KnowledgeBase.name.ilike(f"%{q}%"))
    if is_public is not None:
        query = query.filter(KnowledgeBase.is_public.is_(is_public))
    page = paginate(apply_sort(query, sort, SORTABLE, [KnowledgeBase.id.asc()]), params)
    page["items"] = _serialize(db, page["items"])
    return page


def create_kb(db: Session, data, user) -> dict:
    """新建知识库，记录创建人；权限字段是初始权限（之后在访问权限页签改，update_access），非 admin 不能把自己排除在外。写审计 create。

    绑定的向量模型必须存在且启用 —— 建完之后入库与检索都按它走，绑错了要等上传文档才报错，
    所以在这里就拦住（404 不存在 / 400 已停用，与项目其他"引用的对象"口径一致）。
    """
    _check_not_shut_out(user.role, data.is_public, data.visible_roles)
    model = db.get(EmbeddingModel, data.embedding_model_id)
    if model is None:
        raise BizError(404, f"向量模型不存在：{data.embedding_model_id}")
    if not model.is_enabled:
        raise BizError(400, f"向量模型「{model.name}」已停用，不能用于新建知识库")
    kb = KnowledgeBase(
        name=data.name,
        description=data.description,
        embedding_model_id=data.embedding_model_id,
        chunk_size=data.chunk_size,
        chunk_overlap=data.chunk_overlap,
        is_public=data.is_public,
        visible_roles=data.visible_roles or [],
        created_by=user.id,
    )
    db.add(kb)
    db.flush()
    # 顺序很关键：先序列化、再写审计。
    # record_audit 自带 commit，会把当前事务里未提交的改动一起提交。如果先审计再序列化，
    # 一旦 _serialize 抛异常（例如关联的向量模型行在并发下被删），接口返回 500 但知识库已经落库 ——
    # 用户看到失败又重试，库里就多出一份同名知识库。
    # 现在序列化失败时还没有 commit，整个事务随请求回滚，不会留下半成品。
    result = _serialize(db, [kb])[0]
    record_audit(db, user, "create", "knowledge_base", kb.id, detail={"name": kb.name, **_policy(kb.is_public, kb.visible_roles)})
    return result


def get_kb(db: Session, kb_id: int, role: str | None) -> KnowledgeBase:
    """按 ID 取该角色可见的知识库：不存在与不可见都是 404「知识库不存在」，不暴露受限库是否存在（docs/15 KB-01）。"""
    kb = db.query(KnowledgeBase).filter(KnowledgeBase.id == kb_id, visible_kb_filter(role)).first()
    if kb is None:
        raise BizError(404, "知识库不存在")
    return kb


def _bound_agents(db: Session, kb_id: int) -> list[dict]:
    """绑定本库的智能体：草稿绑定，或在线智能体的线上版本绑定（与 agent_service.agent_ids_using_models 同一口径）。
    in_live 供访问权限页签判断"已发布、绑定本库、调用者却检索不到"；2026-10-05 前只看草稿，线上绑定而草稿已解绑的漏掉。各一次查询。"""
    draft_ids = {i for (i,) in db.query(Agent.id).filter(Agent.kb_ids.contains([kb_id]))}
    live_ids = {i for (i,) in (
        db.query(Agent.id)
        .join(AgentVersion, (AgentVersion.agent_id == Agent.id) & (AgentVersion.version == Agent.published_version))
        .filter(Agent.status == "published", AgentVersion.snapshot["kb_ids"].contains([kb_id]))
    )}
    ids = draft_ids | live_ids
    if not ids:
        return []
    rows = db.query(Agent.id, Agent.name, Agent.status).filter(Agent.id.in_(ids)).order_by(Agent.id)
    return [{"id": i, "name": n, "status": s, "in_draft": i in draft_ids, "in_live": i in live_ids} for i, n, s in rows]


def get_kb_detail(db: Session, kb_id: int, user: User) -> dict:
    """详情：基础字段 + 统计 + 绑定它的智能体 + 各身份能否检索（access，由检索闸门 kb_allows 算，前端不另写规则）。

    另给 default_chunk_rules（按本库 chunk_size / chunk_overlap 算出的默认分段规则，docs/15 KB-05）：
    导入向导的表单初始值只从这里取，前端不另写一份默认值 —— 两处各写一份必然漂移。
    """
    from app.rag.chunk_rules import default_chunk_rules

    kb = get_kb(db, kb_id, user.role)
    access = {name: kb_allows(role, kb) for name, role in ACCESS_ROLES.items()}
    return {**_serialize(db, [kb])[0], "agents": _bound_agents(db, kb_id), "access": access,
            "default_chunk_rules": default_chunk_rules(kb.chunk_size, kb.chunk_overlap).model_dump()}


def update_kb(db: Session, kb_id: int, data, user: User) -> dict:
    """更新知识库的名称、描述与切片参数（切片参数只影响之后上传的文档）。权限不在这里改，走 update_access（docs/15 KB-01）。
    有改动才写审计 update，detail 只记改了哪些字段。"""
    kb = get_kb(db, kb_id, user.role)
    fields = ("name", "description", "chunk_size", "chunk_overlap")
    changed = [f for f in fields if getattr(kb, f) != getattr(data, f)]
    for f in changed:
        setattr(kb, f, getattr(data, f))
    if changed:
        record_audit(db, user, "update", "knowledge_base", kb.id, detail={"name": kb.name, "changed": changed})
    else:
        db.commit()
    db.refresh(kb)
    return _serialize(db, [kb])[0]


def update_access(db: Session, kb_id: int, data, user: User) -> dict:
    """改访问权限：改完立即生效（检索按本行当前的 is_public / visible_roles 鉴权，不读切片快照，已入库的切片不用重新解析）。
    非 admin 不能把自己排除在外（400）。有变化时 policy_version +1（切片 meta 记的是入库时的版本，据此能看出快照已过期），
    并写审计 update_access，detail 记改前改后；没变化原样返回、不写审计。"""
    kb = get_kb(db, kb_id, user.role)
    _check_not_shut_out(user.role, data.is_public, data.visible_roles)
    before, after = _policy(kb.is_public, kb.visible_roles), _policy(data.is_public, data.visible_roles)
    if before != after:
        kb.is_public = after["is_public"]
        kb.visible_roles = after["visible_roles"]
        kb.policy_version = (kb.policy_version or 1) + 1
        record_audit(db, user, "update_access", "knowledge_base", kb.id, detail={"name": kb.name, "before": before, "after": after})
        db.refresh(kb)
    return get_kb_detail(db, kb_id, user)


def list_access_changes(db: Session, kb_id: int, user: User, params: PageParams) -> dict:
    """访问权限的变更记录：建库时的初始权限（create）与每次改权限（update_access），新的在前。
    审计接口只对 admin 开放，这里只给能看到这个库的人看本库的这两类记录，不带 IP。"""
    get_kb(db, kb_id, user.role)
    query = db.query(AuditLog).filter(AuditLog.resource == "knowledge_base", AuditLog.resource_id == kb_id,
                                      AuditLog.action.in_(ACCESS_LOG_ACTIONS)).order_by(AuditLog.id.desc())
    return paginate(query, params, _access_change)


def _access_change(a: AuditLog) -> dict:
    """审计行 → 变更记录。建库记录没有改前，detail 本身就是初始权限；改权限记录取 detail 的 before / after。"""
    detail = a.detail or {}
    if a.action == "create":
        before, after = None, _policy(detail.get("is_public", True), detail.get("visible_roles"))
    else:
        before, after = detail.get("before"), detail.get("after")
    return {"id": a.id, "action": a.action, "username": a.username,
            "created_at": a.created_at.isoformat() if a.created_at else None, "before": before, "after": after}


# 引用说明里最多点名几个：知识库可能被几十个智能体用着，409 的文案不该变成一屏名字
REF_NAMES_IN_MESSAGE = 5


def _ref_names(names: list[str]) -> str:
    """引用方名字的可读清单：超过 REF_NAMES_IN_MESSAGE 个时只点名前几个并给出总数。"""
    shown = names[:REF_NAMES_IN_MESSAGE]
    text = "、".join(f"「{n}」" for n in shown)
    return f"{text} 等 {len(names)} 个" if len(names) > len(shown) else text


def _live_agent_refs(db: Session, kb_id: int) -> list[str]:
    """线上版本快照里仍绑着本知识库的智能体名称（只算在线智能体，与 model_service.delete_model 同一口径）。

    草稿引用不拦：删除时把它从草稿的 kb_ids 里摘掉（见 delete_kb）。
    线上版本是不可变快照，改不了 —— 删掉知识库后快照里的 id 悬空，检索静默少一路召回，
    对话看起来只是"知识库里没有相关内容"，所以只能拒绝删除。
    一次查询（join 线上版本），不逐行查库。
    """
    snap_kb_ids = AgentVersion.snapshot["kb_ids"]
    rows = (
        db.query(Agent.name)
        .join(AgentVersion, (AgentVersion.agent_id == Agent.id) & (AgentVersion.version == Agent.published_version))
        .filter(Agent.status == "published", snap_kb_ids.contains([kb_id]))
        .order_by(Agent.id)
        .all()
    )
    return [name for (name,) in rows]


def _live_workflow_refs(db: Session, kb_id: int) -> list[str]:
    """线上版本快照里仍引用本知识库的工作流名称（知识库检索节点的 config.kb_id）。

    工作流节点按 kb_id 引用（engine.py 的 _make_kb_node 读 config.kb_id），线上快照不可变；
    删掉知识库后该节点会以"知识库不存在"的检索结果静默继续（retrieve 对不存在的库返回空），
    所以一并拦。一次查询：jsonb_array_elements 展开线上版本的节点。
    """
    from sqlalchemy import text

    rows = db.execute(text(
        "select w.name from workflows w "
        "join workflow_versions wv on wv.workflow_id = w.id and wv.version = w.published_version "
        "cross join lateral jsonb_array_elements(coalesce(wv.snapshot->'graph'->'nodes', '[]'::jsonb)) as node "
        "where w.status = 'published' and node->>'type' = 'kb_retrieval' "
        "and (node->'config'->>'kb_id') = cast(:kb_id as text) "
        "order by w.id"
    ), {"kb_id": kb_id}).all()
    return [name for (name,) in rows]


def delete_kb(db: Session, kb_id: int, user: User) -> None:
    """删除知识库，文档与切片由数据库外键 CASCADE 级联删除；写审计 delete（与删除同一次提交）。

    **先查线上引用（docs/09 第 4 节待做项）**：被在线智能体的线上版本快照、或已发布工作流的知识库检索节点
    引用时 409 并点名引用方 —— 线上快照不可变，删掉之后检索只是安静地少一路召回，
    用户分不清"库里没内容"和"库没了"。口径与 model_service.delete_model 一致。

    草稿引用不拦（与删除工具同一处理）：agents.kb_ids 是 JSONB 列表、无外键，
    删除后不会级联清理，这里主动把它从所有草稿的 kb_ids 里移除，不留悬空 id。
    """
    kb = get_kb(db, kb_id, user.role)
    live_agents = _live_agent_refs(db, kb_id)
    live_workflows = _live_workflow_refs(db, kb_id)
    if live_agents or live_workflows:
        parts = []
        if live_agents:
            parts.append(f"智能体 {_ref_names(live_agents)} 的线上版本")
        if live_workflows:
            parts.append(f"工作流 {_ref_names(live_workflows)} 的线上版本")
        raise BizError(409, f"该知识库仍被 {'、'.join(parts)} 引用，无法删除；请先发布不再使用它的新版本，或下线相关智能体 / 工作流")
    agents = db.query(Agent).filter(Agent.kb_ids.contains([kb_id])).all()
    for a in agents:
        if kb_id in a.kb_ids:
            a.kb_ids = [x for x in a.kb_ids if x != kb_id]
    name = kb.name
    db.delete(kb)
    record_audit(db, user, "delete", "knowledge_base", kb_id,
                 detail={"name": name, "detached_agents": len(agents)})


def upload_policy() -> dict:
    """上传策略（前端 accept 与大小预检用，不在前端硬编码）。"""
    return {"extensions": list(UPLOAD_EXTENSIONS), "max_mb": settings.KB_UPLOAD_MAX_MB}


def upload_too_large() -> BizError:
    return BizError(413, f"文件超过 {settings.KB_UPLOAD_MAX_MB} MB 上限")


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


def check_upload(db: Session, kb_id: int, user: User, filename: str | None, size: int | None) -> tuple[str, str]:
    """读文件内容之前的校验：知识库存在且可见（404）、文件名清洗、扩展名在白名单（400）、已知大小时先比上限（413）。
    返回 (清洗后的文件名, 扩展名)。.xls 单独提示：openpyxl 读不了老格式，此前上传后必然解析失败，不为它引入新依赖。"""
    get_kb(db, kb_id, user.role)
    name = safe_filename(filename)
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext == "xls":
        raise BizError(400, "不支持 .xls（老版 Excel），请另存为 .xlsx 后上传")
    if ext not in UPLOAD_EXTENSIONS:
        raise BizError(400, f"不支持的文件类型（{'.' + ext if ext else '没有扩展名'}），支持：{', '.join(UPLOAD_EXTENSIONS)}")
    if size is not None and size > settings.KB_UPLOAD_MAX_MB * 1024 * 1024:
        raise upload_too_large()
    return name, ext


def create_document_from_path(db: Session, kb_id: int, user: User, name: str, ext: str, path: str,
                              content_type: str, pending: bool = False) -> Document:
    """上传文档（从本地临时文件流式写 MinIO）：对象名带 uuid 前缀防重名，库记录初始为 uploading，
    由异步解析管道置 ready/failed。name / ext 须先经 check_upload 清洗与校验；空文件 400。
    写审计 upload。临时文件由这里负责删除（无论成功失败）。

    pending=True（auto_process=false，docs/15 KB-05 两阶段导入）：只落库为"待处理"，不排队；
    用户先在导入向导里预览分段结果，再调 process 按规则处理。processing_node 留空，由 process 写成本节点。

    为什么不再收 bytes：上限 200MB，整块读进内存后同一次上传里会同时存在多份副本，
    几个并发就能把只有 1.7GB 内存的机器撑爆。fput_object 按块读文件，内存占用与大小无关。
    """
    import os

    size = os.path.getsize(path)
    object_name = ""
    try:
        if size == 0:
            raise BizError(400, "文件是空的")
        get_kb(db, kb_id, user.role)
        object_name = f"{uuid.uuid4().hex}_{name}"
        upload_path(object_name, path, size, content_type or "application/octet-stream")
    finally:
        # 临时文件无论上传成功与否都要删：失败时留在 /tmp 就是垃圾
        try:
            os.unlink(path)
        except OSError:
            logger.warning("上传临时文件清理失败 path=%s", path)

    from app.rag.pipeline import NODE_NAME
    # 记下由本节点处理：共享库上另一台后端重启时不会来抢这篇（pending 的还没开始处理，由 process 再写）
    doc = Document(kb_id=kb_id, name=name, file_path=object_name, file_type=ext,
                   status="pending" if pending else "uploading",
                   processing_node=None if pending else NODE_NAME)
    db.add(doc)
    db.flush()
    _audit_document(db, user, "upload", doc)
    db.refresh(doc)
    return doc


def _audit_document(db: Session, user: User, action: str, doc: Document) -> None:
    """文档操作的审计（upload / delete / reprocess / resume）：detail 带所属知识库与文件名；连同调用方未提交的修改一起提交。"""
    record_audit(db, user, action, "document", doc.id, detail={"kb_id": doc.kb_id, "name": doc.name})


def _doc_dict(d: Document, manual_chunk_count: int = 0) -> dict:
    return {
        "id": d.id, "kb_id": d.kb_id, "name": d.name, "file_type": d.file_type, "status": d.status,
        "chunk_count": d.chunk_count, "chunk_total": d.chunk_total, "error": d.error,
        "is_enabled": d.is_enabled,
        # 人工新增的切片数单独给：chunk_count 仍只算解析产物（处理进度据此计算，见 pipeline._write_batch）
        "manual_chunk_count": manual_chunk_count,
        "created_at": d.created_at.isoformat() if d.created_at else None,
        # 处理进度：前端按 chunk_count / chunk_total 算百分比，按 processing_started_at 算速度与剩余，按 finished_at 算总耗时
        "processing_started_at": d.processing_started_at.isoformat() if d.processing_started_at else None,
        "finished_at": d.finished_at.isoformat() if d.finished_at else None,
        "heartbeat_at": d.heartbeat_at.isoformat() if d.heartbeat_at else None,
        "resume_offset": d.resume_offset or 0,
        "processing_node": d.processing_node,
        # 分段规则快照（docs/15 KB-05）：NULL = 老上传方式 / 改造前的文档，处理时按知识库当前参数 + 默认规则
        "chunk_rules": d.chunk_rules,
    }


def _manual_chunk_counts(db: Session, doc_ids: list[int]) -> dict[int, int]:
    """一页文档各自的人工切片数：一次分组查询，不逐篇查（docs/06 禁 N+1）。"""
    if not doc_ids:
        return {}
    rows = (
        db.query(DocumentChunk.doc_id, func.count(DocumentChunk.id))
        .filter(DocumentChunk.doc_id.in_(doc_ids), DocumentChunk.source == "manual")
        .group_by(DocumentChunk.doc_id)
        .all()
    )
    return {doc_id: int(count) for doc_id, count in rows}


REBUILD_REASONS = ("degraded", "other_dim", "other_model")


def _rebuild_reason(db: Session, kb: KnowledgeBase):
    """切片"需要重建"的原因（CASE 表达式，非空即需要重建；docs/09 第 4 节「降级前入库的切片无法批量重建」）。

    一个切片只归一个原因，按顺序判：
    - degraded：入库时向量服务失败、降级成了 hash 向量（meta.embedding_mode = hash）—— 向量列有值，但不是语义向量；
    - other_dim：本库当前维度那一列是空的 —— 切片是用别的维度入的库（绑定的向量模型改过维度，或多列迁移前的存量），
      检索时整片被排除在外；
    - other_model：入库时记下的模型名与本库当前绑定的不同（同维度改了模型名）—— 向量空间不同，混进检索就是噪声。
      meta 里没记模型名的早期切片无从判断，不算。
    重建就是重新解析（清掉切片、按当前绑定的模型重新入库），复用文档的批量 reprocess，不另做一条只重算向量的管道。
    绑定的模型行不存在（外键是 RESTRICT，正常不会发生）时返回 None：没有判据，调用方按"没有需要重建的"处理。
    """
    model = db.get(EmbeddingModel, kb.embedding_model_id)
    if model is None or not embedding_dims.is_supported(model.dim):
        return None
    column = embedding_dims.orm_column(model.dim)
    mode = DocumentChunk.meta["embedding_mode"].astext
    used = DocumentChunk.meta["embedding_model"].astext
    return case(
        (mode == MODE_HASH, "degraded"),
        (column.is_(None), "other_dim"),
        (and_(used.is_not(None), used != model.model_name), "other_model"),
        else_=None,
    )


def get_rebuild_status(db: Session, kb_id: int, user: User) -> dict:
    """知识库里需要重建的切片：按原因计数，另给涉及的文档数（文档列表 needs_rebuild=true 列的就是这些）。
    按需查询（知识库页打开与批量操作后各一次），不放进文档列表的轮询里：大库要扫一遍该库的切片。两条查询。"""
    kb = get_kb(db, kb_id, user.role)
    by_reason = dict.fromkeys(REBUILD_REASONS, 0)
    reason = _rebuild_reason(db, kb)
    if reason is None:
        return {"kb_id": kb.id, "stale_documents": 0, "stale_chunks": 0, "by_reason": by_reason}
    # 先在子查询里给每片算出原因再分组：直接 GROUP BY 一个带绑定参数的 CASE，换成服务端参数化的驱动时会被判为两个不同的表达式
    tagged = db.query(DocumentChunk.doc_id.label("doc_id"), reason.label("reason")).filter(DocumentChunk.kb_id == kb.id).subquery()
    stale = tagged.c.reason.is_not(None)
    for name, count in db.query(tagged.c.reason, func.count()).filter(stale).group_by(tagged.c.reason).all():
        by_reason[name] = int(count)
    documents = db.query(func.count(func.distinct(tagged.c.doc_id))).filter(stale).scalar() or 0
    return {"kb_id": kb.id, "stale_documents": int(documents), "stale_chunks": sum(by_reason.values()), "by_reason": by_reason}


def list_documents(db: Session, kb_id: int, user: User, params: PageParams, status: str | None = None, q: str | None = None, file_type: str | None = None,
                   created_from: datetime | None = None, created_to: datetime | None = None, sort: SortParams | None = None,
                   needs_rebuild: bool | None = None) -> dict:
    """分页列出知识库内文档：状态 / 类型精确，名称模糊，上传时间区间，白名单排序（默认新上传在前）。
    needs_rebuild=True 只列含需要重建切片的文档（判据见 _rebuild_reason）；False 与不传一样不筛。"""
    kb = get_kb(db, kb_id, user.role)
    query = db.query(Document).filter(Document.kb_id == kb_id)
    if needs_rebuild:
        reason = _rebuild_reason(db, kb)
        query = query.filter(false()) if reason is None else query.filter(
            exists().where(DocumentChunk.doc_id == Document.id, reason.is_not(None)))
    if status:
        query = query.filter(Document.status == status)
    if q:
        query = query.filter(Document.name.ilike(f"%{q}%"))
    if file_type:
        query = query.filter(Document.file_type == file_type)
    if created_from is not None:
        query = query.filter(Document.created_at >= created_from)
    if created_to is not None:
        query = query.filter(Document.created_at < created_to)
    page = paginate(apply_sort(query, sort, DOC_SORTABLE, [Document.id.desc()]), params)
    counts = _manual_chunk_counts(db, [d.id for d in page["items"]])
    page["items"] = [_doc_dict(d, counts.get(d.id, 0)) for d in page["items"]]
    return page


def _get_document(db: Session, kb_id: int, doc_id: int, role: str | None) -> Document:
    """取知识库内的文档：知识库须对该角色可见（否则 404「知识库不存在」），文档须属于该库（否则 404「文档不存在」）。"""
    get_kb(db, kb_id, role)
    doc = db.get(Document, doc_id)
    if doc is None or doc.kb_id != kb_id:
        raise BizError(404, "文档不存在")
    return doc


def get_document(db: Session, kb_id: int, doc_id: int, user: User) -> dict:
    """单篇文档详情：与列表项同形（含 is_enabled 与 manual_chunk_count），给前端文档二级页用。"""
    doc = _get_document(db, kb_id, doc_id, user.role)
    return _doc_dict(doc, _manual_chunk_counts(db, [doc.id]).get(doc.id, 0))


def set_document_enabled(db: Session, kb_id: int, doc_id: int, is_enabled: bool, user: User) -> dict:
    """文档启停（docs/15 KB-04）：停用后整篇不参与检索，切片与处理进度原样保留，随时可再启用。
    有变化才写审计（enable / disable，resource=document）；没变化原样返回。"""
    doc = _get_document(db, kb_id, doc_id, user.role)
    if doc.is_enabled == is_enabled:
        return _doc_dict(doc, _manual_chunk_counts(db, [doc.id]).get(doc.id, 0))
    doc.is_enabled = is_enabled
    db.flush()
    result = _doc_dict(doc, _manual_chunk_counts(db, [doc.id]).get(doc.id, 0))
    record_audit(db, user, "enable" if is_enabled else "disable", "document", doc.id,
                 detail={"kb_id": doc.kb_id, "name": doc.name})
    return result


def document_download(db: Session, kb_id: int, doc_id: int, user: User) -> dict:
    """原文件下载（docs/15 KB-04）：从 MinIO 流式读取，返回文件名 / Content-Type / 字节流生成器。

    对象不存在 404「原文件不存在」—— 先用 stat_object 判存在，不能等生成器开始产出再抛：
    那时响应头已经发出，前端只会看到断流。流式返回，不把最大 200MB 的文件读进内存。
    审计在开始流式输出前写（与知识库导出一致）。
    """
    doc = _get_document(db, kb_id, doc_id, user.role)
    if not doc.file_path or stat_object(doc.file_path) is None:
        raise BizError(404, "原文件不存在")
    record_audit(db, user, "download", "document", doc.id, detail={"kb_id": doc.kb_id, "name": doc.name})
    return {
        "name": doc.name,
        "file_type": doc.file_type,
        "media_type": DOCUMENT_MEDIA_TYPES.get((doc.file_type or "").lower(), "application/octet-stream"),
        "stream": iter_object(doc.file_path),
    }


def delete_document(db: Session, kb_id: int, doc_id: int, user: User) -> None:
    """删除文档（切片级联删除）；文档必须属于该知识库，否则按不存在处理。写审计 delete（与删除同一次提交）。

    对象存储里的原文件也要删：库里删行不会连带删 MinIO 对象，不清就是永久垃圾
    （桶只增不减；技能路径一直是显式清的，这条之前漏了）。
    顺序：先落库、再删对象 —— 库删失败时对象还在，可以重试；反过来先删对象、库又失败，
    文档还在但原文件没了，重新解析会直接失败。删对象失败只记日志不抛：文档行已经删掉，
    此时再报错会让调用方以为没删成而重试。
    """
    doc = _get_document(db, kb_id, doc_id, user.role)
    object_name = doc.file_path
    db.delete(doc)
    _audit_document(db, user, "delete", doc)
    if object_name:
        try:
            remove_object(object_name)
        except Exception:
            logger.warning("文档已删除但原文件清理失败 doc_id=%s object=%s", doc_id, object_name, exc_info=True)


def prepare_reprocess(db: Session, kb_id: int, doc_id: int, user: User) -> Document:
    """重新解析前的准备：只允许 ready / failed 的文档（处理中 400）；清掉解析产物与错误、状态回到 uploading。
    实际解析由路由放进后台任务（process_document），与首次上传同一条管道。写审计 reprocess。

    只删 source='parsed' 的切片：人工新增的是独立资产，重新解析后保留（docs/15 KB-04 / D-29）。
    解析切片按新原文重建，边界对不齐的旧内容不会和新内容并存。

    pending（docs/15 KB-05 两阶段导入）还没开始处理，不在这里重建：409 指引用「设置分段并处理」，
    否则用户按老"重新解析"点下去，文档会以参数快照为空的老方式切一遍，规则不是他刚配的。
    """
    doc = _get_document(db, kb_id, doc_id, user.role)
    if doc.status == "pending":
        raise BizError(409, "文档还没开始处理，请用「设置分段并处理」")
    if doc.status not in ("ready", "failed"):
        raise BizError(400, "文档正在处理中，请稍后再试")
    db.query(DocumentChunk).filter(DocumentChunk.doc_id == doc.id, DocumentChunk.source == "parsed").delete(synchronize_session=False)
    doc.status = "uploading"
    doc.error = None
    doc.chunk_count = 0
    doc.chunk_total = None
    doc.processing_started_at = None
    doc.finished_at = None
    doc.heartbeat_at = None
    doc.resume_offset = 0
    _audit_document(db, user, "reprocess", doc)
    db.refresh(doc)
    return doc


def is_stalled(doc: Document, now: datetime | None = None) -> bool:
    """处理中但超过 INGEST_STALL_SECONDS 没有心跳：多半是后端被杀或向量服务卡死。"""
    if doc.status not in ("uploading", "parsing", "chunking"):
        return False
    last = doc.heartbeat_at or doc.processing_started_at or doc.created_at
    if last is None:
        return True
    return (now or datetime.now(timezone.utc)) - last > timedelta(seconds=settings.INGEST_STALL_SECONDS)


def prepare_resume(db: Session, kb_id: int, doc_id: int, user: User) -> Document:
    """续处理前的准备：失败的文档、或处理中但已无心跳（中断）的文档，接着已入库的片继续；正常处理中的 400。
    切片保留不动，由管道核对总数后决定接着做还是重来；状态回到 uploading 排队。写审计 resume。

    pending 还没开始处理（两阶段导入的第一阶段）：409「文档还没开始处理」，别让用户以为"续"能跑起来。
    """
    from app.rag.pipeline import NODE_NAME
    doc = _get_document(db, kb_id, doc_id, user.role)
    if doc.status == "pending":
        raise BizError(409, "文档还没开始处理")
    if doc.status == "ready":
        raise BizError(400, "文档已处理完成，如需重建请用重新解析")
    if doc.status != "failed" and not is_stalled(doc):
        raise BizError(400, "文档正在处理中，请稍后再试")
    doc.status = "uploading"
    doc.error = None
    doc.finished_at = None
    doc.processing_node = NODE_NAME
    doc.heartbeat_at = datetime.now(timezone.utc)
    _audit_document(db, user, "resume", doc)
    db.refresh(doc)
    return doc


PREVIEW_MAX_CHUNKS = 50
# 预览最多同时跑 2 个（docs/15 KB-05）：预览是同步解析整篇文件，几篇大表格并发就能把进程拖住。
# 非阻塞取信号量，满了直接 429 让用户稍后再试，不排队 —— 排队只会让请求线程池一起堵住。
PREVIEW_SLOTS = 2


def prepare_process(db: Session, kb_id: int, doc_id: int, rules, user: User) -> Document:
    """把 pending 文档按给定规则投入处理：带前置条件的 UPDATE（pending → uploading），并写规则快照。

    单条失败抛 BizError（由 run_batch 收进 failed 清单，不影响同批其他文档）：
    - 文档不属于该库 / 库不可见：404；
    - 状态不是 pending（已处理过、或连点两次）：影响 0 行 → 400「文档不在待处理状态」，
      不会把一篇正在跑或已完成、用的是别的规则的文档按新规则重排一遍。

    processing_node 写成本节点：共享库上两台后端，文档只由排队它的节点处理。
    schedule_processing 由路由在**提交之后**调用（record_audit 里已提交），
    否则后台线程可能读不到 uploading 状态与快照。
    """
    from app.rag.pipeline import NODE_NAME

    doc = _get_document(db, kb_id, doc_id, user.role)
    now = datetime.now(timezone.utc)
    updated = db.query(Document).filter(Document.id == doc.id, Document.status == "pending").update({
        Document.status: "uploading",
        Document.chunk_rules: rules.model_dump(),
        Document.processing_node: NODE_NAME,
        Document.heartbeat_at: now,
        Document.error: None,
        Document.chunk_count: 0,
        Document.chunk_total: None,
        Document.processing_started_at: None,
        Document.finished_at: None,
        Document.resume_offset: 0,
    }, synchronize_session=False)
    if not updated:
        raise BizError(400, "文档不在待处理状态")
    _audit_document(db, user, "process", doc)  # record_audit 自带 commit，快照与状态一起落库
    db.refresh(doc)
    return doc


def preview_document(db: Session, kb_id: int, doc_id: int, rules, user: User) -> dict:
    """按给定规则把原文件切一遍给用户看（docs/15 KB-05）：任意状态的文档都能预览，**不落库、不改文档、不写审计**。

    与真正处理走同一个 chunk_rules.build_chunks：预览的总片数必须等于随后 process 得到的 chunk_total，
    否则用户按预览满意了、入库却是另一个结果。
    只返回前 PREVIEW_MAX_CHUNKS 片（前端就是给人看的），统计与 total 按全部切片算。
    解析失败（坏文件、没有工作表）400 带可读原因；原文件不在 MinIO 404。
    """
    import os
    import tempfile

    from app.rag.chunk_rules import available_sheets, build_chunks

    doc = _get_document(db, kb_id, doc_id, user.role)
    if not doc.file_path or stat_object(doc.file_path) is None:
        raise BizError(404, "原文件不存在")
    warnings: list[str] = []
    with tempfile.TemporaryDirectory() as tmp:
        local_path = os.path.join(tmp, "source." + (doc.file_type or "bin"))
        if not os.path.realpath(local_path).startswith(os.path.realpath(tmp) + os.sep):
            raise BizError(400, f"文件类型不合法：{doc.file_type!r}")
        download_file(doc.file_path, local_path)
        try:
            chunks = build_chunks(local_path, doc.file_type, rules, warnings=warnings)
            sheets = available_sheets(local_path, doc.file_type)
        except ValueError as e:
            # 解析不了的输入（损坏的 xlsx、扫描版 PDF 等）是用户可改的：400 + 原因，不是服务端故障
            raise BizError(400, str(e) or "文件解析失败") from e
        except Exception as e:  # noqa: BLE001 第三方解析库对坏文件抛的异常类型不固定
            logger.warning("文档 %s 预览解析失败：%s", doc_id, e)
            raise BizError(400, f"文件解析失败：{e}") from e
    lengths = [len(chunk["content"]) for chunk in chunks]
    total = len(lengths)
    return {
        "total": total,
        "chunks": [{"index": index, "content": chunk["content"], "length": len(chunk["content"]), "meta": chunk["meta"]}
                   for index, chunk in enumerate(chunks[:PREVIEW_MAX_CHUNKS], start=1)],
        "stats": {
            "min_length": min(lengths) if lengths else 0,
            "max_length": max(lengths) if lengths else 0,
            "avg_length": round(sum(lengths) / total) if total else 0,
        },
        "available_sheets": sheets,
        "warnings": warnings,
    }


def apply_document_batch_action(db: Session, kb_id: int, doc_id: int, action: str, user: User) -> Document | None:
    """文档批量操作的单条执行（delete / reprocess）；reprocess 返回准备好的文档供路由排队解析。"""
    if action == "delete":
        delete_document(db, kb_id, doc_id, user)
        return None
    return prepare_reprocess(db, kb_id, doc_id, user)


def search_kb(db: Session, kb_id: int, user: User, query: str, top_k: int, debug: bool = False) -> dict:
    """检索评测：知识库须对当前角色可见（否则 404，2026-10-05 前是 200 + kb_denied），按当前角色检索；
    debug=True 返回检索统计（命中数 / 权限拦截数），否则只返回命中片段。"""
    get_kb(db, kb_id, user.role)
    if debug:
        return retrieve_with_stats(kb_id, query, top_k, role=user.role)
    return {"items": retrieve(kb_id, query, top_k, role=user.role)}


# ---------- 导出（docs/15 KB-16）----------


def _chunk_index_expr():
    """切片序号的 SQL 表达式：切片表没有序号列，序号写在 meta.index 里（入库时记的，见 rag/pipeline._write_batch）。

    meta.index 是 JSONB，取出来是文本；直接 cast 成整数排序，遇到非数字的存量值会整条查询报错，
    所以先用 regexp 判一遍是不是数字，是才 cast，不是就当空（排最后）。位数限到 9 位：超出 int4 的数字串
    （人工写坏的 meta）cast 时同样会让整条导出报错，而入库记的序号远到不了 10 亿。
    排序键与取出的值是同一个表达式，两者不会打架。
    """
    text = DocumentChunk.meta["index"].astext
    return cast(case((text.regexp_match(r"^-?[0-9]{1,9}$"), text), else_=None), Integer)


def _export_rows(kb_id: int) -> Iterator[tuple]:
    """按 (doc_id, 切片序号) 升序流式取切片：doc_id / doc_name / 序号 / 内容 / meta / 启停 / 来源。

    自己开 SessionLocal：StreamingResponse 的生成器在路由返回之后才开始消费，此时请求作用域的
    db 已被 Depends 关闭。yield_per 分批取行，避免把整个库的切片一次性读进内存（最大的库十几万片）。
    向量列不查（query 里只列要的几列），导出的是给人读的内容，不是向量。
    """
    db = SessionLocal()
    try:
        index_expr = _chunk_index_expr()
        query = (
            db.query(
                DocumentChunk.doc_id,
                Document.name.label("doc_name"),
                index_expr.label("chunk_index"),
                DocumentChunk.content,
                DocumentChunk.meta,
                DocumentChunk.is_enabled,
                DocumentChunk.source,
            )
            .join(Document, Document.id == DocumentChunk.doc_id)
            .filter(DocumentChunk.kb_id == kb_id)
            .order_by(DocumentChunk.doc_id.asc(), index_expr.asc().nulls_last(), DocumentChunk.id.asc())
        )
        for doc_id, doc_name, index, content, meta, is_enabled, source in query.yield_per(EXPORT_BATCH):
            yield doc_id, doc_name, index, content, meta, is_enabled, source
    finally:
        db.close()


def _export_csv_stream(kb_id: int) -> Iterator[str]:
    """流式产出 CSV 文本：UTF-8 BOM + 表头 + 逐行。

    BOM 是必须的：Excel 不带 BOM 打开 UTF-8 的中文会乱码。
    单元格转义走 app.core.csv_export（运行记录、审计日志、知识库共用同一套规则）。
    """
    yield CSV_BOM + csv_line(EXPORT_HEADERS)
    for doc_id, doc_name, index, content, meta, is_enabled, source in _export_rows(kb_id):
        row = [doc_id, doc_name, index, content, json.dumps(meta or {}, ensure_ascii=False),
               "true" if is_enabled else "false", source]
        yield csv_line(row)


def _export_jsonl_stream(kb_id: int) -> Iterator[str]:
    """流式产出 JSONL：每行一个 JSON 对象，meta 是对象（不是 CSV 里的字符串），ensure_ascii=False（中文原样可读）。"""
    for doc_id, doc_name, index, content, meta, is_enabled, source in _export_rows(kb_id):
        row = {
            "doc_id": doc_id,
            "doc_name": doc_name,
            "chunk_index": index,
            "content": content,
            "meta": meta or {},
            "is_enabled": is_enabled,
            "source": source,
        }
        yield json.dumps(row, ensure_ascii=False) + "\n"


def export_kb(db: Session, kb_id: int, user: User, fmt: str = "csv") -> Iterator[str]:
    """导出知识库的全部切片（docs/15 KB-16），返回流式文本生成器。

    鉴权：知识库须对当前角色可见（看不到一律 404「知识库不存在」，与本文件其它接口同一口径）。
    格式：只接受 csv / jsonl（路由的 Literal 已挡一层，这里再挡一层 —— 服务层是校验的唯一权威，
    别的调用方绕过路由直接调服务时不能拿到一份格式不对的文件）。
    审计：在返回生成器前写一条 export / knowledge_base，detail 记格式与库名 ——
    导出的是可能含原文的批量数据，没有留痕就无从追溯。
    顺序不能反：鉴权与审计都要在生成器开始 yield 之前做完，此时响应头还没发出，
    出错还能返回正常的错误响应（一旦开始 yield，前端只会看到断流）。
    """
    if fmt not in EXPORT_FORMATS:
        raise BizError(422, f"导出格式只支持 {' / '.join(EXPORT_FORMATS)}，收到 {fmt}")
    kb = get_kb(db, kb_id, user.role)
    record_audit(db, user, "export", "knowledge_base", kb.id, detail={"format": fmt, "name": kb.name})
    if fmt == "jsonl":
        return _export_jsonl_stream(kb.id)
    return _export_csv_stream(kb.id)
