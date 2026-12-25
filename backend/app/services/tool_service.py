from sqlalchemy import func, or_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.audit import record_audit
from app.core.exceptions import BizError
from app.core.pagination import PageParams, SortParams, apply_sort, paginate
from app.core.security import encrypt_secret
from app.db.session import rows_to_dict
from app.db.models import Agent, AgentVersion, Tool, User
from app.services import tool_call_service
from app.tools.builtin import BUILTIN_TOOLS
from app.tools.tool_config import TOOL_CONFIG_FIELDS
from app.tools.executor import execute_tool
from app.tools.permission import ToolCallContext
from app.tools.schema import check_tool_args

SORTABLE = {"id": Tool.id, "name": Tool.name, "type": Tool.type, "timeout": Tool.timeout}
# 请求头键名含这些词就当作凭据（docs/15 RS-06）：凭据要走鉴权配置加密托管，不能放在会原样回传的 config.headers 里
SECRET_HEADER_MARKERS = ("authorization", "cookie", "token", "key", "secret")
# 进审计"改了哪些字段"的对比项；凭据单独记"已更换 / 已清除"，不进对比
_AUDITED_FIELDS = ("name", "description", "type", "config", "timeout", "auth", "group_name")


def secret_header_keys(headers: dict | None) -> list[str]:
    return [k for k in (headers or {}) if any(m in str(k).lower() for m in SECRET_HEADER_MARKERS)]


def _auth_out(t: Tool) -> dict:
    """对外只给鉴权方式与位置和"是否已配置凭据"，凭据本身任何接口都不回传（2026-09-29 前请求头里的 Token 原样返回）。"""
    auth = t.auth or {}
    return {"type": auth.get("type") or "none", "location": auth.get("location"), "name": auth.get("name"), "has_secret": bool(t.secret_enc)}


def _config_out(t: Tool) -> dict:
    """对外返回的 config：内置工具补上代码里的参数声明（tools/builtin.py）。

    这样工具页的在线测试、工作流的工具节点都能按声明生成输入项，不必让人手写 JSON 参数。
    声明只存在于代码、不落库——落库迟早和代码实际接受的不一致。
    """
    if t.type == "builtin":
        out = dict(t.config or {})
        if t.name in BUILTIN_TOOLS:
            out["parameters"] = BUILTIN_TOOLS[t.name].parameters
        # 配置项声明也一起下发，工具页据此渲染表单（声明在代码里，不落库）
        fields = TOOL_CONFIG_FIELDS.get(t.name)
        if fields:
            out["config_fields"] = [
                {"key": f.key, "label": f.label, "description": f.description, "kind": f.kind,
                 "min": f.min, "max": f.max, "step": f.step, "unit": f.unit,
                 "placeholder": f.placeholder, "default": f.default}
                for f in fields
            ]
        return out
    return t.config


def _to_dict(t: Tool, agents_count: int = 0, creator: str | None = None, server_name: str | None = None) -> dict:
    """工具对外形态。

    MCP 工具（docs/17 §5.2）额外带 mcp_server_id / remote_name / mcp_server_name，
    工具页据此打「MCP · 某某服务器」标签；这三项对其它类型恒为 None。
    """
    return {
        "id": t.id, "name": t.name, "description": t.description, "type": t.type,
        "config": _config_out(t), "timeout": t.timeout, "is_enabled": t.is_enabled, "agents_count": agents_count,
        "auth": _auth_out(t), "created_by": t.created_by, "created_by_username": creator,
        "mcp_server_id": t.mcp_server_id, "remote_name": t.remote_name, "mcp_server_name": server_name,
        "group_name": t.group_name,
        "updated_at": t.updated_at.isoformat() if t.updated_at else None,
    }


def _server_names(db: Session, tools: list) -> dict[int, str]:
    """MCP 工具所属服务器的名字。一次查完，不逐行查库。"""
    from app.db.models import McpServer

    ids = {t.mcp_server_id for t in tools if t.mcp_server_id}
    if not ids:
        return {}
    return rows_to_dict(db.query(McpServer.id, McpServer.name).filter(McpServer.id.in_(ids)).all())


def _creators(db: Session, tools: list) -> dict:
    ids = {t.created_by for t in tools if t.created_by}
    return rows_to_dict(db.query(User.id, User.username).filter(User.id.in_(ids)).all()) if ids else {}


def _check_auth(data, has_secret_after: bool) -> None:
    """鉴权与凭据的组合校验（格式由 ToolIn 管）。

    内置工具与 HTTP 工具是两套语义，分开校验：

    内置工具：能力由代码实现，没有"怎么发请求"这回事，因此**不允许**配置鉴权方式；
      但它可以有自己的一份密钥（如 web_search 的搜索 API Key）——那份凭据存
      secret_enc、由工具自己解密使用，与"鉴权方式"无关，所以这里放行 secret。

    HTTP 工具：选了鉴权方式就必须有凭据，没选却填了凭据也拒绝，免得以为生效了。
    """
    kind = data.auth.type
    if data.type == "builtin":
        if kind != "none":
            raise BizError(400, "内置工具不需要鉴权方式；它的密钥请在工具配置里填")
        return
    if data.type == "mcp":
        # MCP 工具的地址、凭据、白名单全在 mcp_servers 那一行上（docs/17 §5.2），
        # 工具行只是同步产物：在这里填鉴权方式不会有任何效果，拒绝掉免得以为生效了
        if kind != "none":
            raise BizError(400, "MCP 工具的地址与凭据在「MCP 连接器」里配置，工具本身不需要鉴权方式")
        return
    check_http_auth(kind, has_secret_after, data.secret)


def check_http_auth(kind: str, has_secret_after: bool, secret: str | None) -> None:
    """HTTP 工具的鉴权方式与凭据要么都有、要么都没有。表单保存与导入接口文档共用。"""
    if kind != "none" and not has_secret_after:
        raise BizError(400, f"鉴权方式为 {kind}，请填写凭据")
    if kind == "none" and secret:
        raise BizError(400, "没有选择鉴权方式，凭据不会被使用；请先选择鉴权方式")


def _check_builtin_name(data) -> None:
    """内置工具按名字找实现，名字必须在目录里（422）：随便起名能存进去，但一调用就是"未知工具"。"""
    if data.type == "builtin" and data.name not in BUILTIN_TOOLS:
        raise BizError(422, f"没有名为「{data.name}」的内置工具，可选：{'、'.join(BUILTIN_TOOLS)}")


def ensure_builtin_tools(db: Session) -> int:
    """全新库第一次启动时把内置工具目录整个登记进工具表，返回登记了几个。库里已有任何一个内置工具就不动 ——
    使用者删掉的不会自己长回来；之后目录新增的工具由迁移补。"""
    if db.query(Tool.id).filter(Tool.type == "builtin").first() is not None:
        return 0
    rows = [{"name": name, "description": spec.description, "type": "builtin", "config": {}} for name, spec in BUILTIN_TOOLS.items()]
    # 两个实例同时第一次启动时后到的那个撞 uq_tools_name，跳过即可，不能让它起不来
    added = db.execute(insert(Tool).values(rows).on_conflict_do_nothing(index_elements=[Tool.name]).returning(Tool.id)).all()
    db.commit()
    return len(added)


MAX_ALLOWED_HOSTS = 20


def check_allowed_hosts(config: dict | None, tool_type: str) -> None:
    """allowed_hosts 只对 HTTP 工具生效（docs/16 P3a）：存主机名，不带协议、端口与路径，执行时按域名后缀匹配。
    不填或空数组表示过渡期的"放行但每次留日志"，见 tools/permission.check。"""
    hosts = (config or {}).get("allowed_hosts")
    if hosts in (None, []):
        return
    if tool_type not in ("http", "mcp"):
        raise BizError(400, "allowed_hosts 只对 HTTP / MCP 工具生效")
    if not isinstance(hosts, list):
        raise BizError(400, "allowed_hosts 必须是数组")
    if len(hosts) > MAX_ALLOWED_HOSTS:
        raise BizError(400, f"allowed_hosts 最多 {MAX_ALLOWED_HOSTS} 项")
    for host in hosts:
        if not isinstance(host, str) or not host.strip():
            raise BizError(400, "allowed_hosts 里的每一项都必须是非空字符串")
        if "/" in host or ":" in host or len(host) > 255:
            raise BizError(400, f"allowed_hosts 里的 {host!r} 不是合法主机名（只写域名，不带协议、端口与路径）")


def _agents_count_by_tool(db: Session, tool_ids: set[int]) -> dict[int, int]:
    """引用各工具的智能体数（库侧聚合，只回 {工具id: 数量}）。

    原来是把整张 agents 表的 tool_ids 拉回 Python 全量累加 —— 哪怕列表只看第一页 20 条，
    也把全表 JSONB 读进内存。工具页是常开的页面，这个开销随 agents 行数线性增长。
    改成 jsonb_array_elements_text 在库里展开后按 id 分组，开销与表大小解耦。
    """
    from sqlalchemy import text

    if not tool_ids:
        return {}
    # cast(... as int)：参数后紧跟 ::int 会被 SQLAlchemy 的 :name 语法解析错
    rows = db.execute(text(
        "select cast(tid as int) as tid, count(*) as n from agents, "
        "jsonb_array_elements_text(coalesce(tool_ids, '[]'::jsonb)) as tid "
        "where cast(tid as int) = any(:ids) group by tid"
    ), {"ids": list(tool_ids)}).all()
    counts = {tid: 0 for tid in tool_ids}
    for tid, n in rows:
        counts[int(tid)] = int(n)
    return counts


def list_groups(db: Session) -> list[dict]:
    """用过的工具分组与各自的工具数，按名字排序。分组没有单独的表，删光组里的工具它就自然消失。"""
    rows = db.query(Tool.group_name, func.count(Tool.id)).filter(Tool.group_name.isnot(None)).group_by(Tool.group_name).order_by(Tool.group_name).all()
    return [{"name": name, "count": count} for name, count in rows]


def list_tools(db: Session, params: PageParams, q: str | None = None, tool_type: str | None = None, is_enabled: bool | None = None,
               sort: SortParams | None = None, group_name: str | None = None) -> dict:
    """分页列出工具：q 在名称与描述里模糊找，可按类型、启用状态、分组过滤，白名单排序；附引用它的智能体数，
    以及近 7 天的调用数与其中没成功的次数（失败 + 被拒绝，docs/15 RS-09）。"""
    query = db.query(Tool)
    if q:
        query = query.filter(or_(Tool.name.ilike(f"%{q}%"), Tool.description.ilike(f"%{q}%")))
    if group_name:
        query = query.filter(Tool.group_name == group_name)
    if tool_type:
        query = query.filter(Tool.type == tool_type)
    if is_enabled is not None:
        query = query.filter(Tool.is_enabled.is_(is_enabled))
    page = paginate(apply_sort(query, sort, SORTABLE, [Tool.id.asc()]), params)
    counts = _agents_count_by_tool(db, {t.id for t in page["items"]})
    creators = _creators(db, page["items"])
    servers = _server_names(db, page["items"])
    recent = tool_call_service.recent_counts(db, {t.id for t in page["items"]})
    items = []
    for t in page["items"]:
        calls, not_ok = recent.get(t.id, (0, 0))
        server_name = servers.get(t.mcp_server_id) if t.mcp_server_id else None
        items.append({**_to_dict(t, counts.get(t.id, 0), creators.get(t.created_by), server_name),
                      "calls_7d": calls, "calls_7d_failed": not_ok})
    page["items"] = items
    return page


def _check_name_taken(db: Session, name: str, exclude_id: int | None = None) -> None:
    """工具名唯一（409）。

    `tools.name` 在库里没有唯一约束，但它是**工作流 tool 节点引用工具的唯一键**
    （`workflow/engine.py` 按 `Tool.name` 查后 `.first()`）。重名时 `.first()` 会静默取到
    任意一行 —— 工作流看起来配得对、实际调的是另一个工具，运行记录上也看不出来。
    MCP 同步出的名字带服务器名前缀（`{服务器名}_{远端名}`），正常不会与手工工具撞，
    但服务器改名后再同步就会撞上自己旧的那批，所以这里统一判。
    """
    query = db.query(Tool.id).filter(Tool.name == name)
    if exclude_id is not None:
        query = query.filter(Tool.id != exclude_id)
    if db.query(query.exists()).scalar():
        raise BizError(409, f"工具名称「{name}」已存在：工作流节点按名称引用工具，重名会导致调错工具")


def create_tool(db: Session, data, user: User) -> dict:
    """新建工具（type 决定执行方式，config 为各类型工具的参数配置）。凭据加密后存 secret_enc；写审计 create。"""
    _check_auth(data, bool(data.secret))
    _check_builtin_name(data)
    check_allowed_hosts(data.config, data.type)
    _check_name_taken(db, data.name)
    t = Tool(name=data.name, description=data.description, type=data.type, config=data.config, timeout=data.timeout,
             auth=data.auth.stored(), secret_enc=encrypt_secret(data.secret) if data.secret else None,
             group_name=data.group_name, created_by=user.id)
    db.add(t)
    db.commit()
    db.refresh(t)
    record_audit(db, user, "create", "tool", t.id, detail={"name": t.name, "auth": _auth_out(t)["type"]})
    return _to_dict(t, creator=user.username)


def get_tool(db: Session, tool_id: int) -> Tool:
    """按 ID 取工具，不存在抛 BizError(404)。"""
    t = db.get(Tool, tool_id)
    if t is None:
        raise BizError(404, "工具不存在")
    return t


def get_tool_detail(db: Session, tool_id: int) -> dict:
    """工具详情：附引用它的智能体清单（id / name / status）。"""
    t = get_tool(db, tool_id)
    agents = [{"id": a.id, "name": a.name, "status": a.status} for a in db.query(Agent).filter(Agent.tool_ids.contains([tool_id])).order_by(Agent.id).all()]
    server_name = _server_names(db, [t]).get(t.mcp_server_id) if t.mcp_server_id else None
    return {**_to_dict(t, len(agents), _creators(db, [t]).get(t.created_by), server_name), "agents": agents}


def update_tool(db: Session, tool_id: int, data, user: User) -> dict:
    """覆盖式更新工具配置。凭据：secret 不传沿用、传了更换、clear_secret 清除；鉴权方式改成 none 时一并清除。
    写审计 update，detail 只记改了哪些字段，凭据只记"已更换 / 已清除"，不含明文。

    MCP 工具不允许经这里改：它的 config（参数声明、白名单、地址）是同步产物，
    整体覆盖会冲掉远端 inputSchema 转出来的声明，下次调用模型就按错的声明传参。
    要改地址与凭据去「MCP 连接器」改服务器，要更新参数重新同步。启停仍走 toggle。
    """
    t = get_tool(db, tool_id)
    if t.type == "mcp":
        raise BizError(400, "MCP 工具由「MCP 连接器」同步生成，不能在这里编辑；改地址与凭据请改服务器，更新参数请重新同步")
    had_secret = bool(t.secret_enc)
    _check_auth(data, bool(data.secret) or (had_secret and not data.clear_secret))
    check_allowed_hosts(data.config, data.type)
    if data.name != t.name or data.type != t.type:
        _check_builtin_name(data)
    if data.name != t.name:
        _check_name_taken(db, data.name, exclude_id=t.id)
    before = {f: getattr(t, f) for f in _AUDITED_FIELDS}
    t.name = data.name
    t.description = data.description
    t.type = data.type
    t.config = data.config
    t.timeout = data.timeout
    t.auth = data.auth.stored()
    t.group_name = data.group_name
    secret_change = None
    if data.secret:
        t.secret_enc, secret_change = encrypt_secret(data.secret), "已更换"
    elif had_secret and data.clear_secret:
        # 只有显式要求清除才清。不能拿 auth.type == "none" 当条件：
        # 内置工具的 auth 恒为 none（它们的密钥不叫"鉴权方式"），那样写会让每次
        # 改个数字就把密钥顺手清掉（2026-11-06 修）。HTTP 工具改成 none 时，
        # 前端本来就会一并发 clear_secret，语义不变。
        t.secret_enc, secret_change = None, "已清除"
    changed = [f for f in _AUDITED_FIELDS if before[f] != getattr(t, f)]
    db.commit()
    db.refresh(t)
    if changed or secret_change:
        detail = {"name": t.name, "changed": changed, **({"secret": secret_change} if secret_change else {})}
        record_audit(db, user, "update", "tool", t.id, detail=detail)
    return _to_dict(t, creator=_creators(db, [t]).get(t.created_by))


def set_tool_enabled(db: Session, tool_id: int, enabled: bool, user: User) -> dict:
    """启用 / 停用工具（幂等，状态没变不写审计）。停用的工具仍保留在智能体的 tool_ids 里，只是不再暴露给模型（见 langchain_tools.build_tools）。"""
    t = get_tool(db, tool_id)
    if t.is_enabled != enabled:
        t.is_enabled = enabled
        db.commit()
        record_audit(db, user, "enable" if enabled else "disable", "tool", t.id, detail={"name": t.name})
    return {"id": t.id, "is_enabled": t.is_enabled}


# 引用说明里最多点名几个：工具/知识库可能被几十个智能体用着，409 的文案不该变成一屏名字
REF_NAMES_IN_MESSAGE = 5


def _name_list(names: list[str]) -> str:
    """引用方名字的可读清单：超过 REF_NAMES_IN_MESSAGE 个时只点名前几个并给出总数。"""
    shown = names[:REF_NAMES_IN_MESSAGE]
    text = "、".join(f"「{n}」" for n in shown)
    return f"{text} 等 {len(names)} 个" if len(names) > len(shown) else text


def _live_agent_refs(db: Session, tool_id: int) -> list[str]:
    """线上版本快照里仍绑着本工具的智能体名称（只算在线智能体，与 model_service.delete_model 同一口径）。

    草稿引用不拦：删除时会把它从草稿的 tool_ids 里摘掉（见 delete_tool）。
    线上版本是**不可变快照**，改不了 —— 删掉工具后快照里的 id 就悬空，该工具从线上静默消失，
    所以只能拒绝删除，让调用方先发布一版不含它的配置或下线。
    一次查询（join 线上版本），不逐行查库。
    """
    snap_tool_ids = AgentVersion.snapshot["tool_ids"]
    rows = (
        db.query(Agent.name)
        .join(AgentVersion, (AgentVersion.agent_id == Agent.id) & (AgentVersion.version == Agent.published_version))
        .filter(Agent.status == "published", snap_tool_ids.contains([tool_id]))
        .order_by(Agent.id)
        .all()
    )
    return [name for (name,) in rows]


def _live_workflow_refs(db: Session, tool_name: str) -> list[str]:
    """线上版本快照里仍引用本工具的工作流名称。

    工作流的工具节点按 **Tool.name** 引用（engine.py 按名字查后取唯一一行），不是按 id，
    所以判断依据是节点 config.tool_name；这也是工具名必须唯一的原因（_check_name_taken）。
    线上快照不可变，删掉工具后节点会以"工具不存在"失败，因此一并拦。
    一次查询：jsonb_array_elements 展开线上版本的节点（与 _agents_count_by_tool 同一写法）。
    """
    from sqlalchemy import text

    rows = db.execute(text(
        "select w.name from workflows w "
        "join workflow_versions wv on wv.workflow_id = w.id and wv.version = w.published_version "
        "cross join lateral jsonb_array_elements(coalesce(wv.snapshot->'graph'->'nodes', '[]'::jsonb)) as node "
        "where w.status = 'published' and node->>'type' = 'tool' and node->'config'->>'tool_name' = :name "
        "order by w.id"
    ), {"name": tool_name}).all()
    return [name for (name,) in rows]


def delete_tool(db: Session, tool_id: int, user: User) -> None:
    """删除工具。

    **先查线上引用（docs/09 第 4 节待做项）**：被在线智能体的线上版本快照、或已发布工作流的工具节点
    引用时 409 并点名引用方 —— 线上快照不可变，删掉之后该工具从线上静默消失，
    调用方只看到"工具不存在"却查不到是谁删的。口径与 model_service.delete_model 一致。

    草稿引用不拦：tools 与智能体的关联是 agents.tool_ids（JSONB 列表）而非外键，
    删除后不会级联清理，这里主动把该 tool_id 从所有草稿的 tool_ids 里移除，
    避免留下悬空引用（否则对话/工作流运行时会按已不存在的工具做无谓查询或报"工具不存在"）。
    """
    t = get_tool(db, tool_id)
    live_agents = _live_agent_refs(db, tool_id)
    live_workflows = _live_workflow_refs(db, t.name)
    if live_agents or live_workflows:
        parts = []
        if live_agents:
            parts.append(f"智能体 {_name_list(live_agents)} 的线上版本")
        if live_workflows:
            parts.append(f"工作流 {_name_list(live_workflows)} 的线上版本")
        raise BizError(409, f"该工具仍被 {'、'.join(parts)} 引用，无法删除；请先发布不再使用它的新版本，或下线相关智能体 / 工作流")
    agents = db.query(Agent).filter(Agent.tool_ids.contains([tool_id])).all()
    for a in agents:
        if tool_id in a.tool_ids:
            a.tool_ids = [x for x in a.tool_ids if x != tool_id]
    name = t.name
    db.delete(t)
    db.commit()
    record_audit(db, user, "delete", "tool", tool_id, detail={"name": name, "detached_agents": len(agents)})


def apply_batch_action(db: Session, tool_id: int, action: str, user: User) -> None:
    """批量操作的单条执行（enable / disable / delete）。"""
    if action == "delete":
        delete_tool(db, tool_id, user)
    else:
        set_tool_enabled(db, tool_id, action == "enable", user)


async def test_tool(db: Session, tool_id: int, args: dict) -> dict:
    """用给定参数实际执行一次工具，供前端测试配置是否可用。HTTP 工具先按参数声明校验，不合法 400 且不发起调用。
    执行闸门按 admin_test 来源判定（docs/16 P3a）：管理员正在配这个工具，白名单没填好也要能测，
    其余（停用、分享限制）照旧拦。"""
    t = get_tool(db, tool_id)
    try:
        args = check_tool_args(t, args)
    except ValueError as e:
        raise BizError(400, str(e)) from e
    return await execute_tool(t, args, ToolCallContext(tool=t, source="admin_test"))
