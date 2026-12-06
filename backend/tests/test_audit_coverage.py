"""审计覆盖补齐与精确查询（docs/15 OP-05）。

覆盖的失败方式都是静默的：
- 用户增删改不留痕 → 谁把人降级 / 删号了事后查不到；
- 登录被拒只记"有人试过"不记原因、也不记是哪个账号 → 停用与爆破看不出来；
- 定时任务"立即执行"能绕过停用消耗额度，却没有操作记录；
- username 用 ILIKE 但没转义 % / _ → 搜 "100%" 捞回一片；
- 导出只导当前页 / 不带 BOM / 不转义公式 → 用户拿到的是残缺或会被 Excel 当公式执行的文件。

覆盖：用户建改删审计与 detail.changes、三种登录被拒 reason、立即执行审计、user_id 精确过滤、
% 与 _ 按字面量、导出列头 / 行数 / BOM / 公式注入 / 超限 400 / 权限 403 / 导出审计、
csv_export 与 sql_like 纯函数。
"""
from __future__ import annotations

import csv
import io
import re
import uuid
from decimal import Decimal
from types import SimpleNamespace

from app.core.csv_export import CSV_BOM, csv_cell, csv_line
from app.core.sql_like import contains_pattern
from app.db.models import AuditLog, ScheduledJob, User, Workflow
from app.db.session import SessionLocal
from app.services import audit_service, auth_service, schedule_service


def _uid() -> str:
    return uuid.uuid4().hex[:8]


def _audits(client, headers, **params) -> list[dict]:
    res = client.get("/api/v1/audit-logs", headers=headers, params={"page_size": 100, **params})
    assert res.status_code == 200, res.text
    return res.json()["items"]


def _login_failed(username: str) -> dict | None:
    """按尝试的用户名取最近一条 login_failed（失败时用户名不一定对应真实账号，只能查 detail）。"""
    db = SessionLocal()
    try:
        row = (db.query(AuditLog)
               .filter(AuditLog.action == "login_failed", AuditLog.detail["username"].astext == username)
               .order_by(AuditLog.id.desc()).first())
        return None if row is None else {"user_id": row.user_id, "detail": row.detail}
    finally:
        db.close()


def _purge_user_audits(user_id: int, username: str) -> None:
    db = SessionLocal()
    try:
        db.query(AuditLog).filter(AuditLog.resource == "user", AuditLog.resource_id == user_id).delete(synchronize_session=False)
        db.query(AuditLog).filter(AuditLog.action == "login_failed",
                                  AuditLog.detail["username"].astext == username).delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()


def _add_audit(db, *, username: str, action: str, resource: str = "auth", detail: dict | None = None,
               user_id: int | None = None, ip: str | None = None, resource_id: int | None = None) -> AuditLog:
    row = AuditLog(username=username, action=action, resource=resource, detail=detail or {},
                   user_id=user_id, ip=ip, resource_id=resource_id)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _drop_audits(ids: list[int]) -> None:
    if not ids:
        return
    db = SessionLocal()
    try:
        db.query(AuditLog).filter(AuditLog.id.in_(ids)).delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()


def _export(client, headers, params: dict):
    return client.get("/api/v1/audit-logs/export", headers=headers, params=params)


# --------------------------------------------------------------- 1. 用户增删改

def test_user_create_update_delete_are_audited(client, auth_headers):
    """建 / 改 / 删各一条审计；改用户只记真正变化的字段；detail 全文不含口令。"""
    username = "pytest-audit-user-" + _uid()
    password = "Pytest-Pw-" + _uid() + "!"
    created = client.post("/api/v1/users", headers=auth_headers,
                          json={"username": username, "password": password, "role": "caller"})
    assert created.status_code == 200, created.text
    user_id = created.json()["id"]
    try:
        create_audits = _audits(client, auth_headers, resource="user", resource_id=user_id, action="create")
        assert len(create_audits) == 1
        assert create_audits[0]["detail"] == {"username": username, "role": "caller"}
        assert password not in str(create_audits[0]["detail"])

        # 只改角色：changes 只含 role，不把没变的 is_active 也记进去
        updated = client.put(f"/api/v1/users/{user_id}", headers=auth_headers, json={"role": "developer"})
        assert updated.status_code == 200, updated.text
        update_audits = _audits(client, auth_headers, resource="user", resource_id=user_id, action="update")
        assert len(update_audits) == 1
        assert update_audits[0]["detail"]["changes"] == {"role": {"before": "caller", "after": "developer"}}
        assert password not in str(update_audits[0]["detail"])

        # 再提交一次同样的角色：没有变化就不该多一条审计
        again = client.put(f"/api/v1/users/{user_id}", headers=auth_headers, json={"role": "developer"})
        assert again.status_code == 200, again.text
        assert len(_audits(client, auth_headers, resource="user", resource_id=user_id, action="update")) == 1

        deleted = client.delete(f"/api/v1/users/{user_id}", headers=auth_headers)
        assert deleted.status_code == 200, deleted.text
        delete_audits = _audits(client, auth_headers, resource="user", resource_id=user_id, action="delete")
        assert len(delete_audits) == 1
        assert delete_audits[0]["detail"] == {"username": username, "role": "developer"}
        assert password not in str(delete_audits[0]["detail"])
    finally:
        client.delete(f"/api/v1/users/{user_id}", headers=auth_headers)
        _purge_user_audits(user_id, username)


# --------------------------------------------------------------- 2. 登录被拒

def test_login_failed_reasons_user_id_and_unchanged_messages(client, auth_headers, monkeypatch):
    """三种被拒都留 login_failed：reason 正确、存在的用户 user_id 有值、不存在的为空；状态码与文案不变。"""
    username = "pytest-login-" + _uid()
    password = "login-pw-123"
    created = client.post("/api/v1/users", headers=auth_headers,
                          json={"username": username, "password": password, "role": "caller"})
    assert created.status_code == 200, created.text
    user_id = created.json()["id"]
    try:
        # 1) 密码错误：401，文案不变，user_id 指向已存在的账号
        bad = client.post("/api/v1/auth/login", json={"username": username, "password": "wrong-pw"})
        assert bad.status_code == 401, bad.text
        assert bad.json()["detail"] == "用户名或密码错误"
        row = _login_failed(username)
        assert row is not None and row["user_id"] == user_id
        assert row["detail"]["reason"] == "bad_credentials"

        # 2) 账号停用：403，文案不变，user_id 有值
        assert client.put(f"/api/v1/users/{user_id}", headers=auth_headers, json={"is_active": False}).status_code == 200
        inactive = client.post("/api/v1/auth/login", json={"username": username, "password": password})
        assert inactive.status_code == 403, inactive.text
        assert inactive.json()["detail"] == "账号已停用"
        row = _login_failed(username)
        assert row is not None and row["user_id"] == user_id
        assert row["detail"]["reason"] == "inactive"

        # 3) 用户名不存在：401，user_id 为空
        missing = "pytest-nouser-" + _uid()
        nope = client.post("/api/v1/auth/login", json={"username": missing, "password": "whatever"})
        assert nope.status_code == 401, nope.text
        assert nope.json()["detail"] == "用户名或密码错误"
        row = _login_failed(missing)
        assert row is not None and row["user_id"] is None
        assert row["detail"]["reason"] == "bad_credentials"

        # 4) 失败次数过多：429，文案不变；锁定时用户名存在也要记上 user_id
        assert client.put(f"/api/v1/users/{user_id}", headers=auth_headers, json={"is_active": True}).status_code == 200
        monkeypatch.setattr(auth_service, "_fail_count", lambda key: auth_service.MAX_LOGIN_FAIL)
        locked = client.post("/api/v1/auth/login", json={"username": username, "password": password})
        assert locked.status_code == 429, locked.text
        assert locked.json()["detail"] == "登录失败次数过多，请10分钟后再试"
        row = _login_failed(username)
        assert row is not None and row["user_id"] == user_id
        assert row["detail"]["reason"] == "locked"
    finally:
        client.delete(f"/api/v1/users/{user_id}", headers=auth_headers)
        _purge_user_audits(user_id, username)


# --------------------------------------------------------------- 3. 定时任务立即执行

def test_schedule_run_now_is_audited(client, auth_headers, monkeypatch):
    """停用的任务也能立即执行，所以必须留痕：操作人、任务名、执行时是否启用。"""
    db = SessionLocal()
    wf_id = None
    try:
        admin = db.query(User).filter(User.username == "admin").first()
        wf = Workflow(name="pytest-runnow-wf-" + _uid(), description="", graph={"nodes": [], "edges": []}, created_by=admin.id)
        db.add(wf)
        db.commit()
        db.refresh(wf)
        wf_id = wf.id
        sj = ScheduledJob(name="pytest-runnow-" + _uid(), workflow_id=wf.id, user_id=admin.id,
                          cron="0 9 * * *", input={}, is_enabled=False)
        db.add(sj)
        db.commit()
        db.refresh(sj)
        sj_id, sj_name = sj.id, sj.name
        # 立即执行是异步的，这里只验接口与审计，不真的跑工作流
        monkeypatch.setattr(schedule_service, "trigger_now", lambda *a, **kw: None)

        res = client.post(f"/api/v1/schedules/{sj_id}/run", headers=auth_headers)
        assert res.status_code == 200, res.text
        audits = _audits(client, auth_headers, resource="schedule", resource_id=sj_id, action="run_now")
        assert len(audits) == 1
        assert audits[0]["detail"] == {"name": sj_name, "enabled": False}
    finally:
        db.rollback()
        if wf_id is not None:
            for job in db.query(ScheduledJob).filter(ScheduledJob.workflow_id == wf_id).all():
                db.delete(job)
            db.commit()
            db.query(AuditLog).filter(AuditLog.resource == "schedule").filter(
                AuditLog.detail["name"].astext.like("pytest-runnow-%")).delete(synchronize_session=False)
            db.delete(db.get(Workflow, wf_id))
            db.commit()
        db.close()


# --------------------------------------------------------------- 4. 精确过滤

def test_audit_user_id_exact_filter(client, auth_headers):
    """user_id 精确过滤：按 id 只返回该操作者的记录，不被同名 / 相似用户名干扰。"""
    db = SessionLocal()
    marker = "pytest-filter-" + _uid()
    user = User(username=marker + "-user", password_hash="x", role="caller")
    rows: list[AuditLog] = []
    try:
        admin = db.query(User).filter(User.username == "admin").first()
        db.add(user)
        db.commit()
        db.refresh(user)
        rows = [
            _add_audit(db, username=marker + "-a", action=marker, user_id=admin.id),
            _add_audit(db, username=marker + "-b", action=marker, user_id=user.id),
        ]
        items = _audits(client, auth_headers, action=marker, user_id=user.id)
        assert [i["id"] for i in items] == [rows[1].id]
        assert items[0]["user_id"] == user.id
    finally:
        _drop_audits([r.id for r in rows])
        db.query(AuditLog).filter(AuditLog.action == marker).delete(synchronize_session=False)
        db.delete(user)
        db.commit()
        db.close()


def test_audit_username_percent_and_underscore_are_literal(client, auth_headers):
    """username 包含匹配把 % 与 _ 当普通字符：搜 "100%" 不能把 "100分" 也捞回来。"""
    db = SessionLocal()
    marker = "pytest-like-" + _uid()
    rows = []
    try:
        rows = [
            _add_audit(db, username=f"{marker}%x", action=marker),
            _add_audit(db, username=f"{marker}zx", action=marker),
            _add_audit(db, username=f"{marker}_y", action=marker),
            _add_audit(db, username=f"{marker}zy", action=marker),
        ]
        percent = _audits(client, auth_headers, action=marker, username=f"{marker}%x")
        assert [i["id"] for i in percent] == [rows[0].id]
        underscore = _audits(client, auth_headers, action=marker, username=f"{marker}_y")
        assert [i["id"] for i in underscore] == [rows[2].id]
    finally:
        _drop_audits([r.id for r in rows])
        db.close()


# --------------------------------------------------------------- 5. 服务端导出

def test_export_csv_headers_rows_bom_and_audit(client, auth_headers):
    """导出列头、行数、BOM、文件名与导出审计都要对；行数必须等于列表 total。"""
    db = SessionLocal()
    marker = "pytest-export-" + _uid()
    rows = []
    try:
        rows = [_add_audit(db, username=f"pytest-export-{_uid()}", action=marker, detail={"i": i}) for i in range(3)]
        res = _export(client, auth_headers, {"action": marker})
        assert res.status_code == 200, res.text
        assert res.content.startswith(b"\xef\xbb\xbf"), "CSV 必须带 UTF-8 BOM，否则 Excel 打开中文乱码"
        assert res.headers["content-type"].startswith("text/csv; charset=utf-8")
        disposition = res.headers["content-disposition"]
        assert disposition.startswith("attachment;")
        assert re.search(r'audit-logs-\d{8}-\d{6}\.csv', disposition), disposition

        parsed = list(csv.reader(io.StringIO(res.content.decode("utf-8-sig"))))
        assert parsed[0] == list(audit_service.EXPORT_HEADERS)
        assert len(parsed) == 4, "表头 + 3 行"
        assert all(len(r) == len(audit_service.EXPORT_HEADERS) for r in parsed)

        listing = client.get("/api/v1/audit-logs", headers=auth_headers,
                             params={"action": marker, "page_size": 1}).json()
        assert listing["total"] == 3

        export_audits = _audits(client, auth_headers, resource="audit_log", action="export")
        mine = [a for a in export_audits if (a["detail"].get("filters") or {}).get("action") == marker]
        assert len(mine) == 1, "导出必须留一条审计"
        assert mine[0]["detail"]["rows"] == 3
    finally:
        _drop_audits([r.id for r in rows])
        db.query(AuditLog).filter(AuditLog.resource == "audit_log", AuditLog.action == "export").filter(
            AuditLog.detail["filters"]["action"].astext == marker).delete(synchronize_session=False)
        db.commit()
        db.close()


def test_export_escapes_formula_injection(client, auth_headers):
    """以 = 开头、制表符开头的单元格前面加单引号，Excel 不会把它当公式执行。"""
    db = SessionLocal()
    marker = "pytest-formula-" + _uid()
    rows = []
    try:
        rows = [_add_audit(db, username="=SUM(1,2)", action=marker, ip="\t=1+1")]
        res = _export(client, auth_headers, {"action": marker})
        assert res.status_code == 200, res.text
        parsed = list(csv.reader(io.StringIO(res.content.decode("utf-8-sig"))))
        assert parsed[1][2] == "'=SUM(1,2)"
        assert parsed[1][7] == "'\t=1+1"
    finally:
        _drop_audits([r.id for r in rows])
        db.close()


def test_export_truncates_long_detail(client, auth_headers):
    """详情超过 2000 字截断并以 … 结尾，避免单行撑爆表格。"""
    db = SessionLocal()
    marker = "pytest-longdetail-" + _uid()
    rows = []
    try:
        rows = [_add_audit(db, username="pytest-longdetail", action=marker, detail={"blob": "a" * 2500})]
        res = _export(client, auth_headers, {"action": marker})
        assert res.status_code == 200, res.text
        parsed = list(csv.reader(io.StringIO(res.content.decode("utf-8-sig"))))
        assert len(parsed[1][8]) == audit_service.EXPORT_DETAIL_MAX + 1
        assert parsed[1][8].endswith("…")
    finally:
        _drop_audits([r.id for r in rows])
        db.close()


def test_export_rejects_over_limit(client, auth_headers, monkeypatch):
    """超过上限 400，detail 带当前行数；上限是模块常量，测试可 monkeypatch。"""
    db = SessionLocal()
    marker = "pytest-limit-" + _uid()
    rows = []
    try:
        rows = [_add_audit(db, username=f"pytest-limit-{i}", action=marker) for i in range(3)]
        monkeypatch.setattr(audit_service, "EXPORT_MAX_ROWS", 2)
        res = _export(client, auth_headers, {"action": marker})
        assert res.status_code == 400, res.text
        assert res.json()["detail"] == "导出超过 2 行（当前 3 行），请缩小筛选范围"
    finally:
        _drop_audits([r.id for r in rows])
        db.close()


def test_export_excludes_its_own_audit_row():
    """导出只导"开始导出那一刻"已有的行：本次导出自己写的 export 审计不能出现在文件里。

    此前先写导出审计、再在生成器里重新查询：筛选条件能匹配到这条审计时（如按导出人筛选），
    文件里多出"导出"自己这一行，行数也比审计里记的 rows 多一。
    """
    exporter = SimpleNamespace(id=None, username="pytest-exporter-" + _uid())
    db = SessionLocal()
    try:
        stream = audit_service.export_audit_logs_csv(db, exporter, username=exporter.username)
        parsed = list(csv.reader(io.StringIO("".join(stream).removeprefix(CSV_BOM))))
        assert parsed == [list(audit_service.EXPORT_HEADERS)], "导出文件里不应出现本次导出自己写的审计"
        written = db.query(AuditLog).filter(AuditLog.username == exporter.username).all()
        assert [(a.action, a.detail["rows"]) for a in written] == [("export", 0)]
    finally:
        db.query(AuditLog).filter(AuditLog.username == exporter.username).delete(synchronize_session=False)
        db.commit()
        db.close()


def test_export_requires_admin(client, auth_headers, caller_headers):
    """developer 与 caller 都不能导出（与审计列表同一个 require_roles("admin")）。"""
    username = "pytest-audit-dev-" + _uid()
    created = client.post("/api/v1/users", headers=auth_headers,
                          json={"username": username, "password": "dev-pw-123", "role": "developer"})
    assert created.status_code == 200, created.text
    dev_id = created.json()["id"]
    try:
        token = client.post("/api/v1/auth/login", json={"username": username, "password": "dev-pw-123"}).json()["token"]
        dev_headers = {"Authorization": "Bearer " + token}
        assert _export(client, dev_headers, {}).status_code == 403
        assert _export(client, caller_headers, {}).status_code == 403
    finally:
        client.delete(f"/api/v1/users/{dev_id}", headers=auth_headers)
        _purge_user_audits(dev_id, username)


# --------------------------------------------------------------- 6. 纯函数

def test_csv_export_rules():
    assert CSV_BOM == "\ufeff"
    assert csv_cell(None) == ""
    assert csv_cell("plain") == "plain"
    assert csv_cell("a,b") == '"a,b"'
    assert csv_cell('a"b') == '"a""b"'
    assert csv_cell("a\nb") == '"a\nb"'
    for raw in ("=1+1", "+1", "-1", "@x", "\tx"):
        assert csv_cell(raw) == "'" + raw
    # 回车开头既加单引号（防公式），又因含回车被整体加引号
    assert csv_cell("\rx") == "\"'\rx\""
    # 数字原样输出：负数以 - 开头但不是公式，加了单引号 Excel 会当文本、没法求和；布尔不算数字
    assert csv_cell(-5) == "-5"
    assert csv_cell(-0.5) == "-0.5"
    assert csv_cell(Decimal("-1.20")) == "-1.20"
    assert csv_cell(0) == "0"
    assert csv_cell(True) == "True"
    assert csv_line(["a", "b,c"]) == 'a,"b,c"\n'


def test_sql_like_contains_pattern():
    assert contains_pattern("abc") == "%abc%"
    assert contains_pattern("100%") == "%100\\%%"
    assert contains_pattern("a_b") == "%a\\_b%"
    assert contains_pattern("a\\b") == "%a\\\\b%"
