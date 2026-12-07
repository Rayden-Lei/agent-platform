"""站内告警（docs/15 OP-11）：四类事件源各自产生告警、按「规则 + 对象」去重与静默、
接口分页 / 已读 / 权限，以及"告警写入失败不影响原流程"。

事件源用真实触发方式驱动：
- 模型熔断：连续失败到阈值（breaker.record_failure）；
- 定时任务：finish_fire / record_skipped / record_missed；
- 文档解析：上传桩 + 下载抛错，真的走 process_document 的失败分支；
- API Key 配额：带 quota 的 Key 连续 authenticate，用 RETURNING 的 used 判阈值。

本文件的告警行没有 pytest- 名字列，测试自己按 dedupe_key 回收（fixture alert_keys）。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from app.config import settings
from app.db.models import AlertEvent, AlertRead, Document, User
from app.db.session import SessionLocal
from app.model_gateway import breaker
from app.rag import pipeline
from app.core import alerts
from app.services import alert_service, api_key_service, retention_service, schedule_fire_service
from tests.conftest import publish_workflow

ALERTS = "/api/v1/alerts"
ALERT_GRAPH = {"nodes": [{"id": "s", "type": "start", "config": {}}, {"id": "e", "type": "end", "config": {}}],
               "edges": [{"from": "s", "to": "e"}]}


def _uid() -> str:
    return uuid.uuid4().hex[:8]


@pytest.fixture
def alert_keys():
    """记录本用例造出的 dedupe_key，结束时删掉对应的告警行（已读记录外键级联）。"""
    keys: list[str] = []
    yield keys
    if not keys:
        return
    db = SessionLocal()
    try:
        db.query(AlertEvent).filter(AlertEvent.dedupe_key.in_(keys)).delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()


@pytest.fixture
def admin_id():
    db = SessionLocal()
    try:
        return db.query(User.id).filter(User.username == "admin").scalar()
    finally:
        db.close()


def _alert(rule: str, key: str) -> AlertEvent | None:
    db = SessionLocal()
    try:
        return db.query(AlertEvent).filter(AlertEvent.rule == rule, AlertEvent.dedupe_key == str(key)).one_or_none()
    finally:
        db.close()


def _is_read(alert_id: int, user_id: int) -> bool:
    db = SessionLocal()
    try:
        return db.query(AlertRead).filter(AlertRead.alert_id == alert_id, AlertRead.user_id == user_id).count() > 0
    finally:
        db.close()


# ---------- 去重与静默 ----------

def test_repeat_merges_within_silence_and_reopens_after(alert_keys, admin_id):
    key = "pytest-alert-dedupe-" + _uid()
    alert_keys.append(key)
    first = alerts.raise_alert("document_parse_failed", key, "warning", "第一次", "旧正文", "/knowledge-bases/1/documents/1")
    assert first is not None
    row = _alert("document_parse_failed", key)
    first_at = row.first_at

    # 静默期内重复：同一行、次数累加、内容取最新
    assert alerts.raise_alert("document_parse_failed", key, "warning", "第二次", "新正文", None) == first
    row = _alert("document_parse_failed", key)
    assert (row.occurrences, row.title, row.detail, row.first_at) == (2, "第二次", "新正文", first_at)

    # 标已读后，静默期内再触发不改变已读状态（不重复打扰）
    db = SessionLocal()
    try:
        alert_service.mark_read(db, first, admin_id)
    finally:
        db.close()
    alerts.raise_alert("document_parse_failed", key, "warning", "第三次", None, None)
    assert _is_read(first, admin_id) is True
    assert _alert("document_parse_failed", key).occurrences == 3

    # 把 last_at 推到静默期之外：再触发要重新变成未读，且仍只更新这一行、first_at 不变
    db = SessionLocal()
    try:
        db.query(AlertEvent).filter(AlertEvent.id == first).update(
            {AlertEvent.last_at: datetime.now(timezone.utc) - timedelta(minutes=settings.ALERT_SILENCE_MINUTES + 1)},
            synchronize_session=False)
        db.commit()
    finally:
        db.close()
    alerts.raise_alert("document_parse_failed", key, "warning", "第四次", None, "/x")
    assert _is_read(first, admin_id) is False
    row = _alert("document_parse_failed", key)
    assert row.title == "第四次" and row.first_at == first_at


# ---------- 四类事件源 ----------

def test_model_breaker_open_creates_error_alert(alert_keys, monkeypatch):
    model_id = 880000 + int(_uid(), 16) % 10000
    alert_keys.append(str(model_id))
    monkeypatch.setattr(settings, "MODEL_BREAKER_FAIL_THRESHOLD", 2)
    breaker.reset()
    try:
        assert breaker.record_failure(model_id, "pytest-alert-model", TimeoutError("上游超时")) is True
        assert _alert("model_breaker_open", model_id) is None  # 未到阈值不告警
        assert breaker.record_failure(model_id, "pytest-alert-model", TimeoutError("上游超时")) is True
    finally:
        breaker.reset()
    row = _alert("model_breaker_open", model_id)
    assert row is not None
    assert (row.severity, row.link, row.occurrences) == ("error", f"/models?open={model_id}", 1)
    assert "pytest-alert-model" in row.title and "连续失败 2 次" in row.detail


def test_schedule_fires_create_alerts_with_distinct_rules(alert_keys, client, auth_headers):
    uid = _uid()
    wf = client.post("/api/v1/workflows", headers=auth_headers,
                     json={"name": "pytest-alert-wf-" + uid, "description": "", "graph": ALERT_GRAPH})
    assert wf.status_code == 200, wf.text
    wf_id = wf.json()["id"]
    publish_workflow(client, auth_headers, wf_id)
    sch = client.post("/api/v1/schedules", headers=auth_headers, json={
        "name": "pytest-alert-sched-" + uid, "workflow_id": wf_id, "cron": "0 9 * * *", "input": {}})
    assert sch.status_code == 200, sch.text
    schedule_id = sch.json()["id"]
    alert_keys.append(str(schedule_id))
    try:
        now = datetime.now(timezone.utc)
        fire_id = schedule_fire_service.start_fire(schedule_id, "manual", now)
        schedule_fire_service.finish_fire(fire_id, "failed", "注入的失败原因")
        schedule_fire_service.record_skipped(schedule_id, now + timedelta(minutes=1), "上一次还没跑完")
        schedule_fire_service.record_missed(schedule_id, now + timedelta(minutes=2), "错过触发窗口")

        failed = _alert("schedule_fire_failed", schedule_id)
        skipped = _alert("schedule_fire_skipped", schedule_id)
        missed = _alert("schedule_fire_missed", schedule_id)
        assert failed.severity == "error" and "注入的失败原因" in failed.detail
        assert skipped.severity == "warning" and missed.severity == "warning"
        assert "pytest-alert-sched-" + uid in failed.title
        assert failed.link == f"/schedules?open={schedule_id}"
    finally:
        client.delete(f"/api/v1/schedules/{schedule_id}", headers=auth_headers)
        client.delete(f"/api/v1/workflows/{wf_id}", headers=auth_headers)


def test_document_parse_failure_creates_warning_alert(alert_keys, client, auth_headers, embedding_model, monkeypatch):
    kb = client.post("/api/v1/knowledge-bases", headers=auth_headers, json={
        "name": "pytest-alert-kb-" + _uid(), "embedding_model_id": embedding_model["id"],
        "chunk_size": 200, "chunk_overlap": 20})
    assert kb.status_code == 200, kb.text
    kb_id = kb.json()["id"]

    def _download(_remote, _local):
        raise RuntimeError("桩：下载失败")

    monkeypatch.setattr(pipeline, "download_file", _download)
    db = SessionLocal()
    try:
        doc = Document(kb_id=kb_id, name="pytest-alert-doc-" + _uid(), file_path="pytest-none",
                       file_type="txt", status="uploading")
        db.add(doc)
        db.commit()
        doc_id = doc.id
    finally:
        db.close()
    alert_keys.append(str(doc_id))
    try:
        pipeline.process_document(doc_id)  # 真实走失败分支，告警是旁路
        row = _alert("document_parse_failed", doc_id)
        assert row is not None
        assert (row.severity, row.occurrences) == ("warning", 1)
        assert "桩：下载失败" in row.detail
        assert row.link == f"/knowledge-bases/{kb_id}/documents/{doc_id}"
        db = SessionLocal()
        try:
            assert db.get(Document, doc_id).status == "failed"
        finally:
            db.close()
    finally:
        client.delete(f"/api/v1/knowledge-bases/{kb_id}", headers=auth_headers)


def test_api_key_quota_alerts_once_per_threshold(alert_keys, client, auth_headers, key_scope):
    uid = _uid()
    made = client.post("/api/v1/api-keys", headers=auth_headers,
                       json={"name": "pytest-alert-key-" + uid, "quota": 5, **key_scope})
    assert made.status_code == 200, made.text
    key = made.json()
    alert_keys.append(str(key["id"]))
    try:
        for _ in range(5):  # used: 1..5；第 4 次到 80%，第 5 次到 100%
            db = SessionLocal()
            try:
                api_key_service.authenticate(db, key["key"])
            finally:
                db.close()
        db = SessionLocal()
        try:
            with pytest.raises(api_key_service.BizError):
                api_key_service.authenticate(db, key["key"])  # 已用尽，第 6 次 429
        finally:
            db.close()
        warn = _alert("api_key_quota_80", key["id"])
        full = _alert("api_key_quota_100", key["id"])
        assert (warn.severity, warn.occurrences, warn.detail) == ("warning", 1, "已用 4 / 配额 5")
        assert (full.severity, full.occurrences, full.detail) == ("error", 1, "已用 5 / 配额 5")
        assert full.link == f"/api-keys?open={key['id']}"
    finally:
        client.delete(f"/api/v1/api-keys/{key['id']}", headers=auth_headers)


def test_unlimited_quota_key_never_alerts(alert_keys, client, auth_headers, key_scope):
    made = client.post("/api/v1/api-keys", headers=auth_headers,
                       json={"name": "pytest-alert-unlimited-" + _uid(), "quota": None, **key_scope})
    assert made.status_code == 200, made.text
    key = made.json()
    alert_keys.append(str(key["id"]))
    try:
        db = SessionLocal()
        try:
            api_key_service.authenticate(db, key["key"])
        finally:
            db.close()
        assert _alert("api_key_quota_80", key["id"]) is None
        assert _alert("api_key_quota_100", key["id"]) is None
    finally:
        client.delete(f"/api/v1/api-keys/{key['id']}", headers=auth_headers)


# ---------- 接口 ----------

def test_alerts_api_pagination_filters_and_read(alert_keys, client, auth_headers):
    keys = ["pytest-alert-api-" + _uid() for _ in range(3)]
    alert_keys.extend(keys)
    ids = [alerts.raise_alert("model_breaker_open", k, "info", "t-" + k, None, "/models") for k in keys]
    assert all(ids)

    page = client.get(ALERTS, headers=auth_headers, params={"severity": "info", "page_size": 2})
    assert page.status_code == 200, page.text
    body = page.json()
    assert body["total"] == 3 and len(body["items"]) == 2 and body["page_size"] == 2
    assert all(item["severity"] == "info" and item["is_read"] is False for item in body["items"])
    second = client.get(ALERTS, headers=auth_headers, params={"severity": "info", "page": 2, "page_size": 2}).json()
    assert second["total"] == 3 and len(second["items"]) == 1

    before = client.get(ALERTS + "/unread-count", headers=auth_headers).json()["count"]
    assert before >= 3
    target = ids[0]
    assert client.post(f"{ALERTS}/{target}/read", headers=auth_headers).status_code == 200
    assert client.post(f"{ALERTS}/{target}/read", headers=auth_headers).status_code == 200  # 幂等
    unread = client.get(ALERTS, headers=auth_headers, params={"severity": "info", "unread_only": True}).json()
    assert target not in {i["id"] for i in unread["items"]} and unread["total"] == 2
    assert client.get(ALERTS + "/unread-count", headers=auth_headers).json()["count"] == before - 1

    assert client.post(ALERTS + "/read-all", headers=auth_headers).status_code == 200
    assert client.post(ALERTS + "/read-all", headers=auth_headers).status_code == 200  # 幂等
    assert client.get(ALERTS + "/unread-count", headers=auth_headers).json()["count"] == 0
    assert client.post(f"{ALERTS}/99999999/read", headers=auth_headers).status_code == 404


def test_alerts_api_rejects_caller_and_api_key(client, auth_headers, key_scope, caller_headers):
    assert client.get(ALERTS, headers=caller_headers).status_code == 403
    assert client.get(ALERTS + "/unread-count", headers=caller_headers).status_code == 403
    assert client.post(ALERTS + "/read-all", headers=caller_headers).status_code == 403

    made = client.post("/api/v1/api-keys", headers=auth_headers,
                       json={"name": "pytest-alert-key403-" + _uid(), **key_scope})
    assert made.status_code == 200, made.text
    key = made.json()
    try:
        bearer = {"Authorization": "Bearer " + key["key"]}
        assert client.get(ALERTS, headers=bearer).status_code == 403
    finally:
        client.delete(f"/api/v1/api-keys/{key['id']}", headers=auth_headers)


# ---------- 旁路失败与保留期 ----------

def test_alert_write_failure_never_breaks_original_flow(alert_keys, client, auth_headers, key_scope, monkeypatch):
    def _boom(*_a, **_kw):
        raise RuntimeError("告警库炸了")

    monkeypatch.setattr(alerts, "raise_alert", _boom)
    # 1) 熔断：写入失败，状态机照常打开、返回值不变
    monkeypatch.setattr(settings, "MODEL_BREAKER_FAIL_THRESHOLD", 1)
    model_id = 990000 + int(_uid(), 16) % 10000
    alert_keys.append(str(model_id))
    breaker.reset()
    try:
        assert breaker.record_failure(model_id, "pytest-alert-fail", TimeoutError("x")) is True
    finally:
        breaker.reset()
    # 2) 配额：第二个请求到阈值时告警抛错，但鉴权照常成功
    made = client.post("/api/v1/api-keys", headers=auth_headers,
                       json={"name": "pytest-alert-fail-key-" + _uid(), "quota": 2, **key_scope})
    assert made.status_code == 200, made.text
    key = made.json()
    alert_keys.append(str(key["id"]))
    try:
        for _ in range(2):
            db = SessionLocal()
            try:
                user, ak, _rl = api_key_service.authenticate(db, key["key"])
                assert user.id and ak.id == key["id"]
            finally:
                db.close()
    finally:
        client.delete(f"/api/v1/api-keys/{key['id']}", headers=auth_headers)
    # 3) 定时任务：finish_fire 照常写回终态
    uid = _uid()
    wf = client.post("/api/v1/workflows", headers=auth_headers,
                     json={"name": "pytest-alert-fail-wf-" + uid, "description": "", "graph": ALERT_GRAPH})
    assert wf.status_code == 200, wf.text
    wf_id = wf.json()["id"]
    publish_workflow(client, auth_headers, wf_id)
    sch = client.post("/api/v1/schedules", headers=auth_headers, json={
        "name": "pytest-alert-fail-sched-" + uid, "workflow_id": wf_id, "cron": "0 9 * * *", "input": {}})
    assert sch.status_code == 200, sch.text
    schedule_id = sch.json()["id"]
    try:
        fire_id = schedule_fire_service.start_fire(schedule_id, "manual", datetime.now(timezone.utc))
        schedule_fire_service.finish_fire(fire_id, "failed", "告警失败也要写回终态")
        db = SessionLocal()
        try:
            assert db.execute(text("SELECT status FROM schedule_fires WHERE id = :id"), {"id": fire_id}).scalar() == "failed"
        finally:
            db.close()
    finally:
        client.delete(f"/api/v1/schedules/{schedule_id}", headers=auth_headers)
        client.delete(f"/api/v1/workflows/{wf_id}", headers=auth_headers)


def test_retention_deletes_only_expired_alerts(alert_keys, monkeypatch):
    old_key, fresh_key = "pytest-alert-old-" + _uid(), "pytest-alert-fresh-" + _uid()
    alert_keys.extend([old_key, fresh_key])
    old_id = alerts.raise_alert("document_parse_failed", old_key, "warning", "旧告警", None, None)
    fresh_id = alerts.raise_alert("document_parse_failed", fresh_key, "warning", "新告警", None, None)
    cutoff = datetime.now(timezone.utc) - timedelta(days=alert_service.ALERT_RETENTION_DAYS + 1)
    db = SessionLocal()
    try:
        db.query(AlertEvent).filter(AlertEvent.id == old_id).update(
            {AlertEvent.last_at: cutoff, AlertEvent.first_at: cutoff}, synchronize_session=False)
        db.commit()
    finally:
        db.close()

    # 其余表的清理打桩成 no-op：本用例只验告警这一条，不碰本机库里的真实旧数据
    real_purge = retention_service._purge_all
    monkeypatch.setattr(retention_service, "_purge_all",
                        lambda db, table, column, cut: real_purge(db, table, column, cut) if table == "alert_events" else 0)
    monkeypatch.setattr(retention_service, "_purge_checkpoints", lambda *_a, **_kw: (0, 0))
    deleted = retention_service.purge_expired()
    assert deleted.get("alert_events") == 1
    db = SessionLocal()
    try:
        assert db.get(AlertEvent, old_id) is None and db.get(AlertEvent, fresh_id) is not None
    finally:
        db.close()
