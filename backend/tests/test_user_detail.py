"""成员管理第一部分（docs/15 OP-13，删除语义按 D-41 方案 B）。

盯的是三件会静默出错的事：
1. **有使用记录的用户被删掉**：会话 / 运行 / API Key / 定时任务都是 ON DELETE CASCADE，
   删一个用过平台的用户会把他的运行记录一起删掉，改写工作台与成本历史 —— 页面看着"清理干净了"，
   成本历史却凭空少了一段，没人报错。
2. **409 文案说不清数量**：只说"仍关联配置资源"却不说是哪些、多少条，管理员不知道该先处理什么。
3. **预览与删除之间新增数据**：预览说"能删"，点下去那一刻已经有记录了 —— 删除必须自己重新判定。

覆盖：有运行记录的用户删不掉（409 + 文案含数量 + 运行记录仍在）、只有配置资源的用户也 409、
什么都没有的用户删得掉且有 delete 审计、审计写失败时用户不被删、删自己 400、
delete-impact 的 can_delete / is_self / blockers 计数、批量删除里被拦的进失败清单、
GET /users/{id} 的 usage_30d 时间窗与 recent_logins 条数与顺序、resources 计数、404 与 403。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.db.models import Agent, AuditLog, Conversation, Run, User
from app.db.session import SessionLocal

PASSWORD = "pytest-Passw0rd"


def _uid() -> str:
    return uuid.uuid4().hex[:6]


def _mk_user(client, auth_headers, role: str = "caller") -> dict:
    """建一个临时账号（用户名带 pytest- 前缀，会话结束会被回收）。"""
    username = f"pytest-udetail-{role}-{_uid()}"
    r = client.post("/api/v1/users", headers=auth_headers, json={"username": username, "password": PASSWORD, "role": role})
    assert r.status_code == 200, r.text
    return r.json()


def _mk_run(user_id: int, *, started_at: datetime, status: str = "success", tokens: int = 100, cost: float = 0.5,
            source: str = "ui") -> int:
    """造一条运行记录（直接写库：运行记录只走 run_service，但这里要精确控制时间窗与 token）。"""
    db = SessionLocal()
    try:
        run = Run(run_type="chat", user_id=user_id, status=status, started_at=started_at,
                   finished_at=started_at, latency_ms=10, input={}, output={}, source=source,
                   token_usage={"prompt_tokens": tokens - 10, "completion_tokens": 10, "total_tokens": tokens},
                   cost=cost)
        db.add(run)
        db.commit()
        return run.id
    finally:
        db.close()


def _drop_run(run_id: int) -> None:
    db = SessionLocal()
    try:
        db.query(Run).filter(Run.id == run_id).delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()


def _user_exists(user_id: int) -> bool:
    db = SessionLocal()
    try:
        return db.get(User, user_id) is not None
    finally:
        db.close()


def _admin_user() -> User:
    """库里的 admin（服务层直调时要一个操作者，审计才写得上）。"""
    db = SessionLocal()
    try:
        return db.query(User).filter(User.username == "admin").first()
    finally:
        db.close()


def _run_count(run_id: int) -> int:
    db = SessionLocal()
    try:
        return db.query(Run).filter(Run.id == run_id).count()
    finally:
        db.close()


# --------------------------------------------------------------- 1. 有使用记录的用户删不掉

def test_user_with_runs_cannot_be_deleted_and_runs_survive(client, auth_headers):
    """有运行记录的用户删除 409：文案带数量，运行记录一条不少地留在库里。"""
    user = _mk_user(client, auth_headers)
    run_id = _mk_run(user["id"], started_at=datetime.now(timezone.utc))
    try:
        r = client.delete(f"/api/v1/users/{user['id']}", headers=auth_headers)
        assert r.status_code == 409, r.text
        detail = r.json()["detail"]
        assert "运行记录 1" in detail, detail
        assert "停用" in detail, detail
        # 人还在、运行记录还在：删不掉正是这一条要保住的
        assert _user_exists(user["id"])
        assert _run_count(run_id) == 1
    finally:
        _drop_run(run_id)
        client.delete(f"/api/v1/users/{user['id']}", headers=auth_headers)


def test_user_with_conversation_cannot_be_deleted(client, auth_headers):
    """有会话的用户删不掉：会话是 CASCADE，删了就跟着没。"""
    model = client.post("/api/v1/models", headers=auth_headers, json={
        "name": "pytest-udetail-model-" + _uid(), "provider": "openai", "api_base": "http://upstream.test/v1",
        "api_key": "sk-test", "model_name": "x", "default_params": {},
    }).json()
    agent = client.post("/api/v1/agents", headers=auth_headers, json={
        "name": "pytest-udetail-agent-" + _uid(), "description": "", "system_prompt": "你是助手", "model_id": model["id"],
    }).json()
    user = _mk_user(client, auth_headers)
    db = SessionLocal()
    try:
        db.query(Agent).filter(Agent.id == agent["id"]).update({"created_by": user["id"]})
        conv = Conversation(user_id=user["id"], kind="agent", agent_id=agent["id"], channel="ui",
                            title="pytest-udetail-conv")
        db.add(conv)
        db.commit()
    finally:
        db.close()
    try:
        r = client.delete(f"/api/v1/users/{user['id']}", headers=auth_headers)
        assert r.status_code == 409, r.text
        assert "会话 1" in r.json()["detail"], r.text
        assert _user_exists(user["id"])
    finally:
        client.delete(f"/api/v1/agents/{agent['id']}", headers=auth_headers)
        client.delete(f"/api/v1/models/{model['id']}", headers=auth_headers)
        client.delete(f"/api/v1/users/{user['id']}", headers=auth_headers)


def test_user_with_only_config_resources_still_gets_409(client, auth_headers):
    """只有配置类资源（智能体）时也是 409（原有行为）：文案带数量。"""
    model = client.post("/api/v1/models", headers=auth_headers, json={
        "name": "pytest-udetail-model-" + _uid(), "provider": "openai", "api_base": "http://upstream.test/v1",
        "api_key": "sk-test", "model_name": "x", "default_params": {},
    }).json()
    user = _mk_user(client, auth_headers)
    agent = client.post("/api/v1/agents", headers=auth_headers, json={
        "name": "pytest-udetail-agent-" + _uid(), "description": "", "system_prompt": "你是助手", "model_id": model["id"],
    }).json()
    db = SessionLocal()
    try:
        db.query(Agent).filter(Agent.id == agent["id"]).update({"created_by": user["id"]})
        db.commit()
    finally:
        db.close()
    try:
        r = client.delete(f"/api/v1/users/{user['id']}", headers=auth_headers)
        assert r.status_code == 409, r.text
        assert "智能体 1" in r.json()["detail"], r.text
    finally:
        client.delete(f"/api/v1/agents/{agent['id']}", headers=auth_headers)
        client.delete(f"/api/v1/models/{model['id']}", headers=auth_headers)
        client.delete(f"/api/v1/users/{user['id']}", headers=auth_headers)


# --------------------------------------------------------------- 2. 什么都没有的用户删得掉

def test_clean_user_can_be_deleted_and_is_audited(client, auth_headers):
    """什么都没有的用户删除成功，并留下一条 delete 审计（detail 只有用户名与角色）。"""
    user = _mk_user(client, auth_headers)
    r = client.delete(f"/api/v1/users/{user['id']}", headers=auth_headers)
    assert r.status_code == 200, r.text
    assert not _user_exists(user["id"])
    audits = client.get("/api/v1/audit-logs", headers=auth_headers,
                        params={"action": "delete", "resource": "user", "resource_id": user["id"]}).json()["items"]
    assert len(audits) == 1
    assert audits[0]["detail"] == {"username": user["username"], "role": user["role"]}


def test_delete_is_not_applied_when_audit_write_fails(client, auth_headers, monkeypatch):
    """审计写失败时用户**不能**被删掉：事务里 flush 了删除，审计一失败整笔回滚。

    修复前是 db.delete → db.commit → record_audit：用户已经删了，审计失败就成了"删了但没记录"。
    这里直接调服务层（让 record_audit 抛异常），断言另一个会话里用户还在。
    """
    from app.services import user_service

    user = _mk_user(client, auth_headers)

    def _boom(*args, **kwargs):
        raise RuntimeError("审计写失败")

    monkeypatch.setattr(user_service, "record_audit", _boom)
    db = SessionLocal()
    try:
        with pytest.raises(RuntimeError, match="审计写失败"):
            user_service.delete_user(db, user["id"], _admin_user())
    finally:
        db.rollback()
        db.close()
    assert _user_exists(user["id"]), "审计写失败时用户不该被删掉"
    monkeypatch.undo()
    client.delete(f"/api/v1/users/{user['id']}", headers=auth_headers)


def test_cannot_delete_self(client, auth_headers):
    """删自己 400（既有行为不变）。"""
    me = client.get("/api/v1/auth/me", headers=auth_headers).json()
    r = client.delete(f"/api/v1/users/{me['id']}", headers=auth_headers)
    assert r.status_code == 400, r.text
    assert "当前登录" in r.json()["detail"]


# --------------------------------------------------------------- 3. delete-impact

def test_delete_impact_counts_blockers_and_flags_self(client, auth_headers):
    """delete-impact：can_delete / is_self / blockers 的计数正确。"""
    user = _mk_user(client, auth_headers)
    run_id = _mk_run(user["id"], started_at=datetime.now(timezone.utc))
    try:
        body = client.get(f"/api/v1/users/{user['id']}/delete-impact", headers=auth_headers).json()
        assert body["can_delete"] is False
        assert body["is_self"] is False
        blockers = {b["kind"]: b for b in body["blockers"]}
        assert blockers["runs"]["count"] == 1 and blockers["runs"]["label"] == "运行记录"
        # 为 0 的不列
        assert "models" not in blockers and "conversations" not in blockers
    finally:
        _drop_run(run_id)
        client.delete(f"/api/v1/users/{user['id']}", headers=auth_headers)

    # 干净的用户：能删
    clean = _mk_user(client, auth_headers)
    body = client.get(f"/api/v1/users/{clean['id']}/delete-impact", headers=auth_headers).json()
    assert body["can_delete"] is True and body["is_self"] is False and body["blockers"] == []
    client.delete(f"/api/v1/users/{clean['id']}", headers=auth_headers)

    # 自己：不能删
    me = client.get("/api/v1/auth/me", headers=auth_headers).json()
    body = client.get(f"/api/v1/users/{me['id']}/delete-impact", headers=auth_headers).json()
    assert body["can_delete"] is False and body["is_self"] is True


def test_delete_impact_unknown_user_is_404(client, auth_headers):
    r = client.get("/api/v1/users/999999999/delete-impact", headers=auth_headers)
    assert r.status_code == 404, r.text


def test_delete_impact_requires_admin(client, auth_headers, caller_headers):
    user = _mk_user(client, auth_headers)
    try:
        assert client.get(f"/api/v1/users/{user['id']}/delete-impact", headers=caller_headers).status_code == 403
    finally:
        client.delete(f"/api/v1/users/{user['id']}", headers=auth_headers)


# --------------------------------------------------------------- 4. 批量删除

def test_batch_delete_blocks_user_with_records_and_deletes_the_rest(client, auth_headers):
    """批量删除：被拦的进失败清单（带原因），其余成功。"""
    blocked = _mk_user(client, auth_headers)
    clean = _mk_user(client, auth_headers)
    run_id = _mk_run(blocked["id"], started_at=datetime.now(timezone.utc))
    try:
        body = client.post("/api/v1/users/batch", headers=auth_headers,
                           json={"ids": [blocked["id"], clean["id"]], "action": "delete"}).json()
        assert body["succeeded"] == [clean["id"]], body
        assert len(body["failed"]) == 1 and body["failed"][0]["id"] == blocked["id"]
        assert "运行记录 1" in body["failed"][0]["detail"], body["failed"]
        assert not _user_exists(clean["id"])
        assert _user_exists(blocked["id"])
    finally:
        _drop_run(run_id)
        client.delete(f"/api/v1/users/{blocked['id']}", headers=auth_headers)


# --------------------------------------------------------------- 5. 用户详情

def test_user_detail_usage_30d_only_counts_window(client, auth_headers):
    """usage_30d 只算窗口内的运行：31 天前那条不计入。"""
    user = _mk_user(client, auth_headers)
    now = datetime.now(timezone.utc)
    recent = _mk_run(user["id"], started_at=now - timedelta(days=2), status="success", tokens=100, cost=0.25)
    old = _mk_run(user["id"], started_at=now - timedelta(days=31), status="success", tokens=999, cost=9.9)
    try:
        body = client.get(f"/api/v1/users/{user['id']}", headers=auth_headers).json()
        usage = body["usage_30d"]
        assert usage["total"] == 1, usage
        assert usage["success"] == 1 and usage["failed"] == 0
        assert usage["total_tokens"] == 100
        assert usage["total_cost"] == pytest.approx(0.25)
        assert usage["success_rate"] == pytest.approx(1.0)
    finally:
        _drop_run(recent)
        _drop_run(old)
        client.delete(f"/api/v1/users/{user['id']}", headers=auth_headers)


def test_user_detail_usage_30d_counts_all_sources_and_failure(client, auth_headers):
    """usage_30d 含全部来源（API Key / 定时任务 / 分享），失败也计入 failed。"""
    user = _mk_user(client, auth_headers)
    now = datetime.now(timezone.utc)
    ids = [
        _mk_run(user["id"], started_at=now, status="success", source="api_key", tokens=50, cost=0.1),
        _mk_run(user["id"], started_at=now, status="failed", source="schedule", tokens=0, cost=0.0),
        _mk_run(user["id"], started_at=now, status="success", source="share", tokens=30, cost=0.2),
        _mk_run(user["id"], started_at=now, status="success", source="debug", tokens=20, cost=0.05),
    ]
    try:
        usage = client.get(f"/api/v1/users/{user['id']}", headers=auth_headers).json()["usage_30d"]
        assert usage["total"] == 4 and usage["success"] == 3 and usage["failed"] == 1
        assert usage["total_tokens"] == 100
        assert usage["total_cost"] == pytest.approx(0.35)
        assert usage["success_rate"] == pytest.approx(3 / 4, abs=1e-4)
    finally:
        for rid in ids:
            _drop_run(rid)
        client.delete(f"/api/v1/users/{user['id']}", headers=auth_headers)


def test_user_detail_usage_30d_is_zero_without_runs(client, auth_headers):
    """没有运行时全是 0，success_rate 为 null（前端显示"-"）。"""
    user = _mk_user(client, auth_headers)
    try:
        usage = client.get(f"/api/v1/users/{user['id']}", headers=auth_headers).json()["usage_30d"]
        assert usage["total"] == 0 and usage["success"] == 0 and usage["failed"] == 0
        assert usage["total_tokens"] == 0 and usage["total_cost"] == 0.0
        assert usage["success_rate"] is None
    finally:
        client.delete(f"/api/v1/users/{user['id']}", headers=auth_headers)


def test_user_detail_recent_logins_are_latest_first_and_capped(client, auth_headers):
    """recent_logins 最多 20 条、新的在前。"""
    user = _mk_user(client, auth_headers)
    db = SessionLocal()
    try:
        rows = [AuditLog(user_id=user["id"], username=user["username"], action="login", resource="auth", detail={},
                         ip=f"10.0.0.{i % 250 + 1}", created_at=datetime.now(timezone.utc) - timedelta(minutes=i))
                for i in range(25)]
        db.add_all(rows)
        db.commit()
    finally:
        db.close()
    try:
        logins = client.get(f"/api/v1/users/{user['id']}", headers=auth_headers).json()["recent_logins"]
        assert len(logins) == 20
        times = [datetime.fromisoformat(r["created_at"]) for r in logins]
        assert times == sorted(times, reverse=True), "新的必须在前面"
        assert all(r["success"] is True for r in logins)
    finally:
        db = SessionLocal()
        try:
            db.query(AuditLog).filter(AuditLog.user_id == user["id"], AuditLog.action == "login").delete(synchronize_session=False)
            db.commit()
        finally:
            db.close()
        client.delete(f"/api/v1/users/{user['id']}", headers=auth_headers)


def test_user_detail_resources_counts(client, auth_headers):
    """resources 只列 count>0 的项，计数正确。"""
    user = _mk_user(client, auth_headers)
    run_id = _mk_run(user["id"], started_at=datetime.now(timezone.utc))
    try:
        body = client.get(f"/api/v1/users/{user['id']}", headers=auth_headers).json()
        resources = {r["kind"]: r for r in body["resources"]}
        assert resources["runs"]["count"] == 1
        assert "models" not in resources
        # 列表项的字段一个不少
        for key in ("id", "username", "role", "is_active", "must_change_password", "created_at", "updated_at"):
            assert key in body, key
    finally:
        _drop_run(run_id)
        client.delete(f"/api/v1/users/{user['id']}", headers=auth_headers)


def test_user_detail_unknown_user_is_404_and_non_admin_403(client, auth_headers, caller_headers):
    assert client.get("/api/v1/users/999999999", headers=auth_headers).status_code == 404
    user = _mk_user(client, auth_headers)
    try:
        assert client.get(f"/api/v1/users/{user['id']}", headers=caller_headers).status_code == 403
    finally:
        client.delete(f"/api/v1/users/{user['id']}", headers=auth_headers)


# --------------------------------------------------------------- 6. 单元：阻断项清单

def test_blockers_spec_covers_all_thirteen_sources():
    """阻断项清单是"删不掉"的唯一来源：少一项就等于漏放一种级联删除。"""
    from app.services import user_service

    kinds = {table for table, _label, _column in user_service._BLOCKER_SPECS}
    assert kinds == {
        "models", "agents", "knowledge_bases", "workflows", "skills", "prompt_templates", "tools",
        "mcp_servers", "agent_shares", "conversations", "runs", "api_keys", "scheduled_jobs",
    }
    labels = {table: label for table, label, _column in user_service._BLOCKER_SPECS}
    assert labels["runs"] == "运行记录" and labels["api_keys"] == "API Key"
