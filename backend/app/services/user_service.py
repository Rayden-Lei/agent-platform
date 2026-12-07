from datetime import datetime, timedelta, timezone

from sqlalchemy import BigInteger, cast, func, literal, select, union_all
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import InstrumentedAttribute

from app.config import settings
from app.core.audit import record_audit
from app.core.exceptions import BizError
from app.core.pagination import PageParams, SortParams, apply_sort, paginate
from app.core.security import hash_password
from app.db.models import (Agent, AgentShare, ApiKey, Conversation, KnowledgeBase, McpServer, ModelConfig, PromptTemplate, Run,
                           ScheduledJob, Skill, Tool, User, Workflow)
from app.db.session import rows_to_dict
from app.schemas import UserCreate, UserOut, UserUpdate
from app.services import auth_service

SORTABLE = {"id": User.id, "username": User.username, "created_at": User.created_at}
DEFAULT_ADMIN_PASSWORD = "admin123"  # 仓库公开的内置口令：只在没配 INITIAL_ADMIN_PASSWORD 时用，并强制首次登录改密


def ensure_initial_admin(db: Session) -> str | None:
    """库里没有 admin 时建一个（应用启动与 scripts/init_db 共用）。口令取 INITIAL_ADMIN_PASSWORD；没配置时用内置默认口令，
    并置 must_change_password —— 2026-10-05 前空库直接以公开口令建管理员且不要求改（docs/15 OP-04）。
    返回建出的口令来源（"configured" / "default"），已存在返回 None；口令本身不进日志与返回值。"""
    if db.query(User).filter(User.username == "admin").first():
        return None
    configured = settings.INITIAL_ADMIN_PASSWORD
    db.add(User(username="admin", password_hash=hash_password(configured or DEFAULT_ADMIN_PASSWORD), role="admin", must_change_password=not configured))
    db.commit()
    return "configured" if configured else "default"


def list_users(db: Session, params: PageParams, q: str | None = None, role: str | None = None, is_active: bool | None = None, sort: SortParams | None = None) -> dict:
    """分页列出用户：q 用户名模糊，可按角色、启用状态过滤，白名单排序。"""
    query = db.query(User)
    if q:
        query = query.filter(User.username.ilike(f"%{q}%"))
    if role:
        query = query.filter(User.role == role)
    if is_active is not None:
        query = query.filter(User.is_active.is_(is_active))
    return paginate(apply_sort(query, sort, SORTABLE, [User.id.asc()]), params)


def create_user(db: Session, data: UserCreate, operator: User | None = None) -> User:
    """新建用户：用户名唯一性先查库（DB 唯一约束兜底），密码只存哈希。
    写审计 create / user，detail 只记用户名与角色，绝不出现口令或哈希。"""
    if db.query(User).filter(User.username == data.username).first():
        raise BizError(409, "用户名已存在")
    u = User(username=data.username, password_hash=hash_password(data.password), role=data.role)
    db.add(u)
    db.commit()
    db.refresh(u)
    if operator is not None:
        record_audit(db, operator, "create", "user", u.id, detail={"username": u.username, "role": u.role})
    return u


def get_user(db: Session, user_id: int) -> User:
    """按 ID 取用户，不存在抛 BizError(404)。"""
    u = db.get(User, user_id)
    if u is None:
        raise BizError(404, "用户不存在")
    return u


def update_user(db: Session, user_id: int, data: UserUpdate, operator: User | None = None) -> User:
    """更新用户：只处理显式传入的字段（role / is_active），其余保持不动。管理员不能停用或降级自己，避免把自己锁在门外。

    写审计 update / user：detail.changes 只记真正变化的字段（{"before", "after"}），
    没有任何变化时不写（避免同一操作点两次留两条一样的记录）。
    """
    u = get_user(db, user_id)
    if operator is not None and operator.id == user_id and (data.is_active is False or (data.role is not None and data.role != "admin")):
        raise BizError(400, "不能停用或降级当前登录的管理员账号")
    changes: dict[str, dict] = {}
    if data.role is not None and data.role != u.role:
        changes["role"] = {"before": u.role, "after": data.role}
        u.role = data.role
    if data.is_active is not None and data.is_active != u.is_active:
        changes["is_active"] = {"before": u.is_active, "after": data.is_active}
        if u.is_active and not data.is_active:
            u.token_version += 1  # 停用即吊销已签发的令牌；重新启用后要重新登录
        u.is_active = data.is_active
    db.commit()
    db.refresh(u)
    if changes and operator is not None:
        record_audit(db, operator, "update", "user", u.id, detail={"username": u.username, "changes": changes})
    return u


def reset_password(db: Session, user_id: int, new_password: str, operator: User, must_change: bool = True) -> None:
    """管理员重置用户密码（只存哈希），写审计但不记录密码。
    token_version +1：该用户已登录的会话立即失效（2026-10-05 前重置不吊销，泄露的会话在有效期内继续可用）；
    must_change 默认为真，该用户下次登录只能先改密（docs/15 OP-04）。"""
    u = get_user(db, user_id)
    u.password_hash = hash_password(new_password)
    u.token_version += 1
    u.must_change_password = must_change
    u.password_changed_at = datetime.now(timezone.utc)
    db.commit()
    record_audit(db, operator, "reset_password", "user", u.id, detail={"username": u.username, "must_change_password": must_change})


# 阻断项清单：配置类资源按 created_by 归属，使用记录按 user_id 归属。
# 顺序即展示顺序（模型 → 智能体 → … → 定时任务），前端与 409 文案都按这个顺序列。
# 表名与列名写死在这里（不是用户输入），拼成一条 UNION ALL 的 SQL 一次取完，
# 不按表循环发查询 —— 13 张表就是 13 次往返，页面每开一次详情都白等一圈。
_BLOCKER_SPECS: tuple[tuple[str, str, InstrumentedAttribute], ...] = (
    ("models", "模型", ModelConfig.created_by),
    ("agents", "智能体", Agent.created_by),
    ("knowledge_bases", "知识库", KnowledgeBase.created_by),
    ("workflows", "工作流", Workflow.created_by),
    ("skills", "技能", Skill.created_by),
    ("prompt_templates", "提示词模板", PromptTemplate.created_by),
    ("tools", "工具", Tool.created_by),
    ("mcp_servers", "MCP 连接器", McpServer.created_by),
    ("agent_shares", "分享链接", AgentShare.created_by),
    ("conversations", "会话", Conversation.user_id),
    ("runs", "运行记录", Run.user_id),
    ("api_keys", "API Key", ApiKey.user_id),
    ("scheduled_jobs", "定时任务", ScheduledJob.user_id),
)


def user_delete_blockers(db: Session, user_id: int) -> list[dict]:
    """该用户名下阻止删除的东西：[{kind, label, count}]，只列 count>0 的。

    配置类资源（created_by）被 RESTRICT 外键挡住，使用记录（user_id）是 ON DELETE CASCADE ——
    后者更危险：删用户会连带删掉他的运行记录与成本历史（docs/15 D-41 方案 B）。

    只按"行存在"计数，不看 is_active / status：停用的资源、已下线的智能体照样算。

    **一条 SQL 拿完**：13 张表用 UNION ALL 拼成一次查询（表名与列名来自上面的声明式清单，
    不拼用户输入），不按表循环发查询 —— 13 次往返会让每次打开详情都白等一圈。
    """
    parts = []
    for table, _label, column in _BLOCKER_SPECS:
        parts.append(
            select(literal(table).label("kind"), func.count().label("n"))
            .select_from(column.class_)
            .where(column == user_id)
        )
    stmt = union_all(*parts)
    counts = {str(k): int(n or 0) for k, n in db.execute(stmt).all()}
    return [{"kind": table, "label": label, "count": counts[table]}
            for table, label, _column in _BLOCKER_SPECS if counts.get(table, 0) > 0]


def _blockers_message(blockers: list[dict]) -> str:
    """409 的文案：按清单顺序列出「标签 数量」，并给出替代动作（停用）。"""
    items = "、".join(f"{b['label']} {b['count']}" for b in blockers)
    return f"该用户仍有关联数据（{items}），不能删除；如需禁止其登录请改为停用"


def user_delete_impact(db: Session, user_id: int, operator: User | None = None) -> dict:
    """删除前的影响预览：{can_delete, is_self, blockers}。只读，不写审计。

    自己时 can_delete=false、is_self=true（服务端也拦，400）。
    """
    get_user(db, user_id)  # 不存在抛 404
    is_self = operator is not None and operator.id == user_id
    blockers = user_delete_blockers(db, user_id)
    return {"can_delete": not blockers and not is_self, "is_self": is_self, "blockers": blockers}


def user_usage_30d(db: Session, user_id: int) -> dict:
    """近 30 天的运行用量：运行数、成功 / 失败、token 与成本。

    时间窗左闭右开、带时区（UTC），字段类型与取整方式照 run_service.summarize_runs
    （runs/summary 那一套）：成本读运行收尾时落库的 cost 快照（改单价不追溯），
    token 读 token_usage 里的三个键，成功率的分母是成功 + 失败。

    只按 user_id 归属，**含全部来源**（对话 / 界面 / API Key / 定时任务 / 分享 / 调试）：
    这是"这个人用了平台多少"的账，不是运营指标口径（那一套不计调试，docs/15 D-05）。
    """
    since = datetime.now(timezone.utc) - timedelta(days=30)
    where = (Run.user_id == user_id, Run.started_at >= since)
    counts = rows_to_dict(db.execute(
        select(Run.status, func.count(Run.id).label("n")).where(*where).group_by(Run.status)
    ).all())
    tokens = db.execute(
        select(
            func.coalesce(func.sum(func.coalesce(cast(Run.token_usage["prompt_tokens"].astext, BigInteger), 0)), 0),
            func.coalesce(func.sum(func.coalesce(cast(Run.token_usage["completion_tokens"].astext, BigInteger), 0)), 0),
            func.coalesce(func.sum(func.coalesce(cast(Run.token_usage["total_tokens"].astext, BigInteger), 0)), 0),
            func.coalesce(func.sum(Run.cost), 0.0),
        ).where(*where)
    ).one()
    total = sum(int(counts.get(s, 0)) for s in ("running", "success", "failed", "cancelled", "awaiting_review"))
    success = int(counts.get("success", 0))
    failed = int(counts.get("failed", 0))
    done = success + failed
    return {
        "total": total,
        "success": success,
        "failed": failed,
        "prompt_tokens": int(tokens[0] or 0),
        "completion_tokens": int(tokens[1] or 0),
        "total_tokens": int(tokens[2] or 0),
        "total_cost": round(float(tokens[3] or 0.0), 6),
        "success_rate": round(success / done, 4) if done else None,
    }


def user_detail(db: Session, user_id: int) -> dict:
    """用户详情：列表项的字段 + 最近登录 + 近 30 天用量 + 名下资源。

    recent_logins 复用 auth_service.login_history 的口径（近 90 天最近 20 次，新的在前）。
    resources 与 user_delete_blockers 同一张清单，但**只列 count>0 的**（为 0 的前端显示"暂无"）。
    """
    u = get_user(db, user_id)
    base = UserOut.model_validate(u).model_dump()
    blockers = user_delete_blockers(db, user_id)
    return {
        **base,
        "recent_logins": auth_service.login_history(db, u),
        "usage_30d": user_usage_30d(db, user_id),
        "resources": blockers,
    }


def delete_user(db: Session, user_id: int, operator: User | None = None) -> None:
    """删除用户：不能删除自己；名下有配置资源或使用记录时一律 409（docs/15 D-41 方案 B）。

    **有使用记录（有会话 / 运行 / API Key / 定时任务）的用户只能停用不能删** ——
    删掉会把他的运行记录级联带走，改写工作台与成本历史。

    阻断项的判定自己重新算（user_delete_blockers），不采信调用方给的预览：
    预览与删除之间可能新增数据，预览说"能删"时删除那一刻可能已经有记录了。

    事务顺序：flush → 审计 → 提交。record_audit 自带 commit，所以先 flush：
    审计写失败时用户行随事务一起回滚，不会出现"人删了却没有审计"。
    """
    u = get_user(db, user_id)
    if operator is not None and operator.id == user_id:
        raise BizError(400, "不能删除当前登录的账号")
    blockers = user_delete_blockers(db, user_id)
    if blockers:
        raise BizError(409, _blockers_message(blockers))
    username, role = u.username, u.role
    db.delete(u)
    db.flush()  # 先把删除落进事务；审计失败时这一行还能回滚
    if operator is not None:
        record_audit(db, operator, "delete", "user", user_id, detail={"username": username, "role": role})
    db.commit()


def apply_batch_action(db: Session, user_id: int, action: str, operator: User) -> None:
    """批量操作的单条执行（enable / disable / delete），对自己的停用 / 删除按 400 进失败清单。"""
    if action == "delete":
        delete_user(db, user_id, operator)
    else:
        update_user(db, user_id, UserUpdate(is_active=(action == "enable")), operator)
