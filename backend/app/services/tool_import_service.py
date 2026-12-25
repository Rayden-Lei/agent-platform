"""从接口文档批量导入 HTTP 工具（docs/15 RS-07，FR-089）：先预览，勾选后再导入。

导入时重新解析一遍文档，只认调用方传来的"选了哪几个、叫什么名字"：请求地址与参数声明以文档为准，
不收前端回传的工具配置，不然预览接口就成了绕过校验的第二个入口。
语义：逐条独立返回结果（docs/04 4.7），能建的建好，建不了的说明原因。
"""
import logging
from dataclasses import asdict

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.audit import record_audit
from app.core.exceptions import BizError
from app.core.security import encrypt_secret
from app.db.models import Tool, User
from app.services import tool_service
from app.tools import openapi_import
from app.tools.openapi_doc import OpenApiError
from app.tools.openapi_import import TOOL_NAME_RE, Operation, ParsedDoc

logger = logging.getLogger(__name__)


def _parse(content: str) -> ParsedDoc:
    try:
        return openapi_import.parse(content)
    except OpenApiError as e:
        raise BizError(400, str(e)) from e


def _taken_names(db: Session, names: set[str]) -> set[str]:
    return {name for (name,) in db.query(Tool.name).filter(Tool.name.in_(names)).all()} if names else set()


def preview(db: Session, content: str) -> dict:
    """解析文档，列出能导入哪些接口。不写库。name_taken 标出默认名字已被占用的，页面上改个名再导入。"""
    doc = _parse(content)
    taken = _taken_names(db, {op.name for op in doc.operations})
    return {**asdict(doc), "operations": [{**asdict(op), "name_taken": op.name in taken} for op in doc.operations]}


def _to_row(op: Operation, name: str, data, user_id: int) -> dict:
    """一个接口草稿 → 工具行。目标地址白名单按服务地址的主机名填好，否则对话里一调就被执行闸门拒绝。"""
    base = (op.server or data.base_url).rstrip("/")
    config = {
        "method": op.method, "url": base + op.path, "headers": {}, "parameters": op.parameters,
        "allowed_hosts": [openapi_import.host_of(base)],
        **({"degraded_params": op.degraded_params} if op.degraded_params else {}),
    }
    tool_service.check_allowed_hosts(config, "http")
    return {
        "name": name, "description": op.description, "type": "http", "config": config, "timeout": data.timeout,
        "auth": data.auth.stored(), "secret_enc": encrypt_secret(data.secret) if data.secret else None,
        "group_name": data.group_name, "created_by": user_id,
    }


def _reject_reason(op: Operation | None, name: str, seen: set[str], taken: set[str]) -> str | None:
    if op is None:
        return "文档里没有这个接口"
    if op.error:
        return op.error
    if not TOOL_NAME_RE.match(name):
        return "名称只能用字母、数字、下划线和连字符，最长 64 个字符"
    if name in seen:
        return "与本次导入的另一个工具重名"
    return f"工具名称「{name}」已存在" if name in taken else None


def import_tools(db: Session, data, user: User) -> dict:
    """按勾选的接口建工具，返回 {"created": [{key, id, name}], "failed": [{key, name, detail}]}。"""
    tool_service.check_http_auth(data.auth.type, bool(data.secret), data.secret)
    operations = {op.key: op for op in _parse(data.content).operations}
    taken = _taken_names(db, {item.name for item in data.items})
    failed: list[dict] = []
    rows: dict[str, dict] = {}
    keys: dict[str, str] = {}
    for item in data.items:
        op = operations.get(item.key)
        reason = _reject_reason(op, item.name, set(rows), taken)
        if op is not None and reason is None:
            try:
                rows[item.name] = _to_row(op, item.name, data, user.id)
                keys[item.name] = item.key
            except OpenApiError as e:
                reason = str(e)
            except BizError as e:
                reason = e.detail
        if reason:
            failed.append({"key": item.key, "name": item.name, "detail": reason})
    created: list[dict] = []
    if rows:
        # 一条语句建完；查重之后别人刚好建了同名工具的，由 uq_tools_name 拦下，只影响那一个
        result = db.execute(insert(Tool).values(list(rows.values())).on_conflict_do_nothing(index_elements=[Tool.name]).returning(Tool.id, Tool.name)).all()
        db.commit()
        created = [{"key": keys[name], "id": tool_id, "name": name} for tool_id, name in result]
        done = {c["name"] for c in created}
        failed += [{"key": keys[n], "name": n, "detail": f"工具名称「{n}」已存在"} for n in rows if n not in done]
    if created:
        record_audit(db, user, "import", "tool", detail={"group": data.group_name, "auth": data.auth.type, "tools": [c["name"] for c in created]})
    logger.info("导入接口文档 user=%s group=%s 成功 %d 个，失败 %d 个", user.id, data.group_name, len(created), len(failed))
    return {"created": created, "failed": failed}
