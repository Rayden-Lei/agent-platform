"""群机器人 webhook 告警推送（docs/15 OP-11，D-42 选 B）。

覆盖权限、创建校验、明文掩码、更新语义、审计、fresh 才推送、签名、重试、限流、超时运行与测试发送。
**绝不真的往外部发请求**：`_post` 与线程池 `_executor` 一律替换为假实现；限流状态每个用例前清空。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import text

from app.core import alert_webhook, alerts
from app.core.security import decrypt_secret
from app.db.models import AlertEvent, AlertWebhook, AuditLog, Run, User
from app.db.session import SessionLocal

WEBHOOKS = "/api/v1/alert-webhooks"
ALERTS = "/api/v1/alerts"
PUBLIC_URL = "https://hooks.example.com/open-apis/bot/v2/hook/token-abcd1234"


def _uid() -> str:
    return uuid.uuid4().hex[:8]


class FakePost:
    """按顺序返回预设结果；结果可写 (status, text) 或异常实例。用完后重复最后一项。"""

    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls: list[alert_webhook._Request] = []

    def __call__(self, request: alert_webhook._Request) -> alert_webhook._Posted:
        self.calls.append(request)
        item = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if isinstance(item, Exception):
            raise item
        return alert_webhook._Posted(*item)


class FakeExecutor:
    """线程池替身：默认同步执行（测试结束不留下后台线程）；run=False 时只记录提交、不执行。"""

    def __init__(self, run: bool = True):
        self.run = run
        self.submitted: list[dict] = []

    def submit(self, fn, *args, **kwargs):
        self.submitted.append(args[0] if args else {})
        if self.run:
            fn(*args, **kwargs)


@pytest.fixture(autouse=True)
def _reset_rate_limit():
    alert_webhook.reset_rate_limit()
    yield
    alert_webhook.reset_rate_limit()


@pytest.fixture
def allow_outbound(monkeypatch):
    """创建成功的用例跳过 DNS / 内网判定（内网拦截另有专门用例走真实实现）。"""
    monkeypatch.setattr(alert_webhook.outbound, "check_url", lambda url, allowed=None: None)


@pytest.fixture
def sync_dispatch(monkeypatch) -> FakeExecutor:
    fake = FakeExecutor()
    monkeypatch.setattr(alert_webhook, "_executor", lambda: fake)
    return fake


@pytest.fixture
def no_sleep(monkeypatch):
    slept: list[float] = []
    monkeypatch.setattr(alert_webhook, "_sleep", lambda seconds: slept.append(seconds))
    return slept


@pytest.fixture
def webhook(client, auth_headers, allow_outbound):
    """建 webhook 并记录 id；用例结束经接口删除。名称统一 pytest- 前缀，cleanup.py 兜底。"""
    created: list[int] = []

    def make(**overrides) -> dict:
        body = {
            "name": "pytest-wh-" + _uid(),
            "kind": "feishu",
            "url": PUBLIC_URL,
            "min_severity": "info",
            "is_enabled": True,
        }
        body.update(overrides)
        res = client.post(WEBHOOKS, headers=auth_headers, json=body)
        assert res.status_code == 200, res.text
        created.append(res.json()["id"])
        return res.json()

    yield make
    for webhook_id in created:
        client.delete(f"{WEBHOOKS}/{webhook_id}", headers=auth_headers)


@pytest.fixture
def alert_keys():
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


def _row(webhook_id: int) -> AlertWebhook | None:
    db = SessionLocal()
    try:
        return db.get(AlertWebhook, webhook_id)
    finally:
        db.close()


def _admin_id() -> int:
    db = SessionLocal()
    try:
        return db.query(User.id).filter(User.username == "admin").scalar()
    finally:
        db.close()


def test_admin_only(client, auth_headers, caller_headers, key_scope):
    """developer / caller / API Key 一律 403：webhook 地址与密钥是平台级凭据。"""
    username = "pytest-wh-dev-" + _uid()
    created = client.post("/api/v1/users", headers=auth_headers,
                          json={"username": username, "password": "dev12345", "role": "developer"})
    assert created.status_code == 200, created.text
    dev_headers = {"Authorization": "Bearer " + client.post(
        "/api/v1/auth/login", json={"username": username, "password": "dev12345"}).json()["token"]}
    key = client.post("/api/v1/api-keys", headers=auth_headers, json={
        "name": "pytest-wh-key-" + _uid(), "workflow_ids": key_scope["workflow_ids"],
    })
    assert key.status_code == 200, key.text
    key_headers = {"Authorization": "Bearer " + key.json()["key"]}
    body = {"name": "pytest-wh-x", "kind": "feishu", "url": "https://example.com/hook"}
    try:
        assert client.get(WEBHOOKS, headers=auth_headers).status_code == 200
        for headers in (dev_headers, caller_headers, key_headers):
            assert client.get(WEBHOOKS, headers=headers).status_code == 403
            assert client.post(WEBHOOKS, headers=headers, json=body).status_code == 403
    finally:
        client.delete(f"/api/v1/api-keys/{key.json()['id']}", headers=auth_headers)
        client.delete(f"/api/v1/users/{created.json()['id']}", headers=auth_headers)


def test_create_validation(client, auth_headers, allow_outbound):
    bad = {"name": "pytest-wh-" + _uid(), "kind": "feishu", "url": PUBLIC_URL}
    assert client.post(WEBHOOKS, headers=auth_headers, json={**bad, "url": "http://x.example.com/h"}).status_code == 422
    assert client.post(WEBHOOKS, headers=auth_headers, json={**bad, "kind": "slack"}).status_code == 422
    # extra 字段必须 422，不能被 Pydantic 默认静默忽略
    assert client.post(WEBHOOKS, headers=auth_headers, json={**bad, "channel": "x"}).status_code == 422
    assert client.post(WEBHOOKS, headers=auth_headers, json={**bad, "secret": "x" * 257}).status_code == 422


def test_create_rejects_private_address(client, auth_headers):
    """内网地址 400（真实 outbound 校验，不 mock）：防止 webhook 被当成访问内网的跳板。"""
    res = client.post(WEBHOOKS, headers=auth_headers, json={
        "name": "pytest-wh-" + _uid(), "kind": "generic", "url": "https://127.0.0.1/hook",
    })
    assert res.status_code == 400
    assert "不允许访问" in res.json()["detail"]


def test_create_duplicate_name(client, auth_headers, webhook):
    first = webhook()
    res = client.post(WEBHOOKS, headers=auth_headers, json={
        "name": first["name"], "kind": "feishu", "url": "https://other.example.com/hook",
    })
    assert res.status_code == 409


def test_max_ten_webhooks(client, auth_headers, webhook):
    for _ in range(10):
        webhook()
    res = client.post(WEBHOOKS, headers=auth_headers, json={
        "name": "pytest-wh-" + _uid(), "kind": "feishu", "url": "https://other.example.com/hook",
    })
    assert res.status_code == 400
    assert "最多" in res.json()["detail"]


def test_list_masks_url_and_never_returns_secret(client, auth_headers, webhook):
    row = webhook(secret="pytest-secret-plain-123")
    res = client.get(WEBHOOKS, headers=auth_headers)
    assert res.status_code == 200
    item = next(x for x in res.json()["items"] if x["id"] == row["id"])
    assert item["url_masked"] == "https://hooks.example.com/…1234"
    assert item["has_secret"] is True
    raw = json.dumps(res.json())
    assert PUBLIC_URL not in raw
    assert "pytest-secret-plain-123" not in raw
    assert '"url"' not in raw and '"secret"' not in raw


def test_update_preserves_url_and_secret_then_clears(client, auth_headers, webhook):
    row = webhook(secret="pytest-secret-plain-123")
    res = client.put(f"{WEBHOOKS}/{row['id']}", headers=auth_headers, json={"name": row["name"] + "-2"})
    assert res.status_code == 200, res.text
    stored = _row(row["id"])
    assert decrypt_secret(stored.url_enc) == PUBLIC_URL
    assert decrypt_secret(stored.secret_enc) == "pytest-secret-plain-123"

    # secret 传 "" = 清除；url 仍保留
    res = client.put(f"{WEBHOOKS}/{row['id']}", headers=auth_headers, json={"secret": ""})
    assert res.status_code == 200
    stored = _row(row["id"])
    assert stored.secret_enc is None
    assert decrypt_secret(stored.url_enc) == PUBLIC_URL


def test_wecom_ignores_secret(client, auth_headers, webhook):
    row = webhook(secret="pytest-secret-plain-123")
    res = client.put(f"{WEBHOOKS}/{row['id']}", headers=auth_headers, json={"kind": "wecom", "secret": "new-secret"})
    assert res.status_code == 200
    assert _row(row["id"]).secret_enc is None


def test_audit_has_no_url_or_secret(client, auth_headers, webhook, allow_outbound):
    row = webhook(secret="pytest-secret-plain-123")
    client.put(f"{WEBHOOKS}/{row['id']}", headers=auth_headers, json={"secret": "replaced-secret", "is_enabled": False})
    client.delete(f"{WEBHOOKS}/{row['id']}", headers=auth_headers)
    db = SessionLocal()
    try:
        logs = db.query(AuditLog).filter(AuditLog.resource == "alert_webhook", AuditLog.resource_id == row["id"]).all()
        assert {log.action for log in logs} >= {"create", "update", "delete"}
        text_all = json.dumps([log.detail for log in logs], ensure_ascii=False)
        assert PUBLIC_URL not in text_all
        assert "pytest-secret-plain-123" not in text_all and "replaced-secret" not in text_all
        assert any(log.action == "update" and log.detail.get("secret_changed") == "已更换" for log in logs)
    finally:
        db.close()


def test_fresh_alert_pushes_once_and_silence_suppresses(client, auth_headers, webhook, sync_dispatch,
                                                        monkeypatch, alert_keys, no_sleep):
    fake = FakePost([(200, '{"code":0}')])
    monkeypatch.setattr(alert_webhook, "_post", fake)
    row = webhook()
    key = "pytest-wh-fresh-" + _uid()
    alert_keys.append(key)

    alerts.raise_alert("document_parse_failed", key, "warning", "第一次", "正文", "/knowledge-bases/1/documents/1")
    assert len(fake.calls) == 1
    assert _row(row["id"]).last_status == "ok"
    content = json.loads(fake.calls[0].body)["content"]["text"]
    assert content.splitlines()[0] == "【警告】第一次"
    assert content.splitlines()[-1] == "累计 1 次"

    # 静默期内重复：只累加次数，不再推送
    alerts.raise_alert("document_parse_failed", key, "warning", "第二次", None, None)
    assert len(fake.calls) == 1

    # 超过静默期：同一口径重新打开，再推送一次
    db = SessionLocal()
    try:
        db.query(AlertEvent).filter(AlertEvent.dedupe_key == key).update(
            {AlertEvent.last_at: datetime.now(timezone.utc) - timedelta(minutes=alerts.silence_minutes() + 1)},
            synchronize_session=False)
        db.commit()
    finally:
        db.close()
    alerts.raise_alert("document_parse_failed", key, "warning", "第三次", None, None)
    assert len(fake.calls) == 2
    # 超静默期只刷新内容与时间，occurrences 保持上次的值（2），不额外 +1
    assert "累计 2 次" in json.loads(fake.calls[1].body)["content"]["text"]


def test_disabled_and_below_severity_not_pushed(client, auth_headers, webhook, sync_dispatch, monkeypatch, alert_keys, no_sleep):
    fake = FakePost([(200, '{"code":0}')])
    monkeypatch.setattr(alert_webhook, "_post", fake)
    webhook(is_enabled=False, min_severity="info")
    filtered = webhook(min_severity="error")
    warn_key = "pytest-wh-filter-w-" + _uid()
    err_key = "pytest-wh-filter-e-" + _uid()
    alert_keys.extend([warn_key, err_key])

    alerts.raise_alert("document_parse_failed", warn_key, "warning", "警告", None, None)
    assert fake.calls == []
    # 用另一个 dedupe_key 发 error：同一 key 在静默期内不算 fresh，不会因为级别升高而补推
    alerts.raise_alert("document_parse_failed", err_key, "error", "错误", None, None)
    assert len(fake.calls) == 1
    assert _row(filtered["id"]).last_status == "ok"


def test_feishu_signature_matches_documentation(monkeypatch):
    ts = 1700000000
    request = alert_webhook._build_request("feishu", PUBLIC_URL, "s3cret", "内容", None, timestamp=ts)
    body = json.loads(request.body)
    assert body["msg_type"] == "text"
    assert body["content"]["text"] == "内容"
    assert body["timestamp"] == "1700000000"
    expected = base64.b64encode(hmac.new(f"{ts}\ns3cret".encode(), b"", hashlib.sha256).digest()).decode()
    assert body["sign"] == expected


def test_dingtalk_signature_appends_query(monkeypatch):
    ts = 1700000000000
    request = alert_webhook._build_request("dingtalk", PUBLIC_URL + "?access_token=t", "s3cret", "内容", None, timestamp=ts)
    from urllib.parse import parse_qs, urlsplit
    query = parse_qs(urlsplit(request.url).query)
    assert query["access_token"] == ["t"]
    assert query["timestamp"] == [str(ts)]
    expected = base64.b64encode(hmac.new(b"s3cret", f"{ts}\ns3cret".encode(), hashlib.sha256).digest()).decode()
    assert query["sign"] == [expected]
    assert json.loads(request.body)["msgtype"] == "text"


def test_generic_signature_and_payload(monkeypatch):
    ts = 1700000000
    snapshot = {"id": 3, "rule": "document_parse_failed", "severity": "warning",
                "title": "标题", "detail": "正文", "link": "/runs/3", "occurrences": 2}
    request = alert_webhook._build_request("generic", PUBLIC_URL, "s3cret", "", snapshot, timestamp=ts)
    assert request.headers["X-Timestamp"] == str(ts)
    expected = "sha256=" + hmac.new(b"s3cret", f"{ts}.".encode() + request.body, hashlib.sha256).hexdigest()
    assert request.headers["X-Signature"] == expected
    assert json.loads(request.body) == {"event": "alert", "alert": snapshot}


def test_message_content_includes_base_url_when_configured(monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "PUBLIC_BASE_URL", "https://ui.example.com")
    content = alert_webhook._alert_content({
        "severity": "error", "title": "熔断", "detail": "x" * 400,
        "occurrences": 5, "link": "/runs/7",
    })
    lines = content.splitlines()
    assert lines[0] == "【错误】熔断"
    assert len(lines[1]) == 300
    assert lines[2] == "累计 5 次"
    assert lines[3] == "https://ui.example.com/runs/7"



def test_retry_until_success(monkeypatch, no_sleep):
    fake = FakePost([(500, ""), (429, ""), (200, '{"errcode":0}')])
    monkeypatch.setattr(alert_webhook, "_post", fake)
    outcome = alert_webhook._post_with_retry("dingtalk", alert_webhook._build_request("dingtalk", PUBLIC_URL, None, "x", None))
    assert outcome.ok is True
    assert len(fake.calls) == 3
    assert no_sleep == [1, 2]


def test_4xx_not_retried(client, auth_headers, webhook, sync_dispatch, monkeypatch, alert_keys, no_sleep):
    fake = FakePost([(403, "forbidden")])
    monkeypatch.setattr(alert_webhook, "_post", fake)
    row = webhook()
    key = "pytest-wh-4xx-" + _uid()
    alert_keys.append(key)
    alerts.raise_alert("document_parse_failed", key, "warning", "四零三", None, None)
    assert len(fake.calls) == 1
    stored = _row(row["id"])
    assert stored.last_status == "failed" and stored.last_error == "HTTP 403"


def test_final_failure_error_has_no_url(client, auth_headers, webhook, sync_dispatch, monkeypatch, alert_keys, no_sleep):
    fake = FakePost([httpx.ConnectError(f"connection failed for {PUBLIC_URL}")])
    monkeypatch.setattr(alert_webhook, "_post", fake)
    row = webhook()
    key = "pytest-wh-net-" + _uid()
    alert_keys.append(key)
    alerts.raise_alert("document_parse_failed", key, "warning", "网络", None, None)
    assert len(fake.calls) == 4  # 初次 + 3 次重试
    stored = _row(row["id"])
    assert stored.last_status == "failed"
    assert PUBLIC_URL not in (stored.last_error or "")
    assert "<webhook 地址>" in (stored.last_error or "")


def test_error_text_masks_signed_dingtalk_url(client, auth_headers, webhook, sync_dispatch, monkeypatch, alert_keys, no_sleep):
    """钉钉加签后实际请求"原地址 + &timestamp=…&sign=…"：报错文本带着它时，access_token 与签名都不能落进 last_error。"""
    seen: list[str] = []

    def blocked(request):
        seen.append(request.url)
        raise alert_webhook.outbound.OutboundBlocked("重定向次数超过 5 次，已放弃：" + request.url)

    monkeypatch.setattr(alert_webhook, "_post", blocked)
    row = webhook(kind="dingtalk", url="https://oapi.example.com/robot/send?access_token=tok-SECRET-9876",
                  secret="SEC-dingtalk-" + _uid())
    key = "pytest-wh-sign-" + _uid()
    alert_keys.append(key)
    alerts.raise_alert("document_parse_failed", key, "warning", "加签", None, None)
    assert len(seen) == 1 and "&sign=" in seen[0]  # 出站拒绝不重试
    sign = seen[0].split("&sign=", 1)[1]
    stored = _row(row["id"]).last_error or ""
    assert stored.startswith("地址被出站策略拒绝")
    assert "tok-SECRET-9876" not in stored and sign not in stored
    assert "sign=***" in stored


def test_clean_error_masks_credential_params_when_url_text_differs():
    """异常里的地址被规范化（主机名大小写等）时原样替换匹配不上，凭据类参数仍要打码。"""
    text = alert_webhook._clean_error(
        "ConnectError for https://OAPI.example.com/robot/send?access_token=tok-XYZ&key=k-1 failed",
        "https://oapi.example.com/robot/send?access_token=tok-XYZ", None)
    assert "tok-XYZ" not in text and "k-1" not in text
    assert "access_token=***" in text and "key=***" in text



def test_rate_limit_skips_sixteenth(client, auth_headers, webhook, sync_dispatch, monkeypatch, alert_keys):
    fake = FakePost([(200, '{"code":0}')])
    monkeypatch.setattr(alert_webhook, "_post", fake)
    row = webhook()
    key = "pytest-wh-rate-" + _uid()
    alert_keys.append(key)
    # 直接调 dispatch 16 次：限流在发送前判定，最后一次应被跳过
    for _ in range(16):
        alert_webhook.dispatch({"id": 1, "rule": "document_parse_failed", "severity": "warning",
                                "title": "限流", "detail": None, "link": None, "occurrences": 1})
    assert len(fake.calls) == 15
    stored = _row(row["id"])
    assert stored.last_status == "skipped"
    assert stored.last_error == "超过每分钟 15 条，已跳过"



def test_test_endpoint_writes_back_result(client, auth_headers, webhook, monkeypatch, no_sleep):
    row = webhook()
    fake = FakePost([(500, "")])
    monkeypatch.setattr(alert_webhook, "_post", fake)
    res = client.post(f"{WEBHOOKS}/{row['id']}/test", headers=auth_headers)
    assert res.status_code == 200
    assert res.json() == {"ok": False, "status_code": 500, "error": "HTTP 500"}
    stored = _row(row["id"])
    assert stored.last_status == "failed" and stored.last_sent_at is not None
    assert PUBLIC_URL not in (stored.last_error or "")

    fake = FakePost([(200, '{"code":0}')])
    monkeypatch.setattr(alert_webhook, "_post", fake)
    res = client.post(f"{WEBHOOKS}/{row['id']}/test", headers=auth_headers)
    assert res.json() == {"ok": True, "status_code": 200, "error": None}
    stored = _row(row["id"])
    assert stored.last_status == "ok" and stored.last_error is None



def test_stuck_runs_alert_once_and_ignore_fresh_runs(client, auth_headers, monkeypatch, alert_keys):
    created = client.post("/api/v1/workflows", headers=auth_headers, json={
        "name": "pytest-wh-runs-" + _uid(), "description": "",
        "graph": {"nodes": [{"id": "s", "type": "start", "config": {}}, {"id": "e", "type": "end", "config": {}}],
                  "edges": [{"from": "s", "to": "e"}]},
    })
    assert created.status_code == 200, created.text
    workflow_id = created.json()["id"]
    admin_id = _admin_id()
    db = SessionLocal()
    try:
        old = Run(run_type="workflow", workflow_id=workflow_id, user_id=admin_id, status="running",
                  started_at=datetime(1980, 1, 1, tzinfo=timezone.utc), source="ui")
        fresh = Run(run_type="workflow", workflow_id=workflow_id, user_id=admin_id, status="running",
                    started_at=datetime.now(timezone.utc), source="ui")
        # started_at 为空的历史行（2026-09-25 前直接构造的运行）：与 run_service.stuck_condition 同口径算卡住
        legacy = Run(run_type="workflow", workflow_id=workflow_id, user_id=admin_id, status="running",
                     started_at=None, source="ui")
        db.add_all([old, fresh, legacy])
        db.commit()
        old_id, fresh_id, legacy_id = old.id, fresh.id, legacy.id
    finally:
        db.close()
    alert_keys.extend([str(old_id), str(fresh_id), str(legacy_id)])

    recorder = FakeExecutor(run=False)
    monkeypatch.setattr(alert_webhook, "_executor", lambda: recorder)
    cutoff = datetime(1981, 1, 1, tzinfo=timezone.utc)

    def pushed(run_id: int) -> list:
        # 只看本用例造的运行：库里别的残留运行也可能被同一轮评估选中，不能断言总条数
        return [s for s in recorder.submitted if s["link"] == f"/runs/{run_id}"]

    assert alerts.raise_stuck_runs(cutoff) >= 2
    assert len(pushed(old_id)) == 1 and pushed(old_id)[0]["id"] is not None
    assert pushed(old_id)[0]["rule"] == "run_stuck"
    assert len(pushed(legacy_id)) == 1
    assert pushed(fresh_id) == []
    alerts.raise_stuck_runs(cutoff)
    assert len(pushed(old_id)) == 1 and len(pushed(legacy_id)) == 1  # 同一条运行只告警一次

    db = SessionLocal()
    try:
        row = db.query(AlertEvent).filter(AlertEvent.rule == "run_stuck", AlertEvent.dedupe_key == str(old_id)).one()
        assert f"运行 #{old_id}" in row.title and "/runs/" + str(old_id) == row.link
        assert db.query(AlertEvent).filter(AlertEvent.rule == "run_stuck", AlertEvent.dedupe_key == str(legacy_id)).count() == 1
        assert db.query(AlertEvent).filter(AlertEvent.rule == "run_stuck", AlertEvent.dedupe_key == str(fresh_id)).count() == 0
    finally:
        db.close()
        client.delete(f"/api/v1/workflows/{workflow_id}", headers=auth_headers)


def test_stuck_runs_limits_to_twenty(client, auth_headers, monkeypatch, alert_keys):
    created = client.post("/api/v1/workflows", headers=auth_headers, json={
        "name": "pytest-wh-runs20-" + _uid(), "description": "",
        "graph": {"nodes": [{"id": "s", "type": "start", "config": {}}, {"id": "e", "type": "end", "config": {}}],
                  "edges": [{"from": "s", "to": "e"}]},
    })
    assert created.status_code == 200, created.text
    workflow_id = created.json()["id"]
    admin_id = _admin_id()
    db = SessionLocal()
    try:
        runs = [Run(run_type="workflow", workflow_id=workflow_id, user_id=admin_id, status="running",
                    started_at=datetime(1990, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=i), source="ui")
                for i in range(25)]
        db.add_all(runs)
        db.commit()
        run_ids = [r.id for r in runs]
    finally:
        db.close()
    alert_keys.extend(str(i) for i in run_ids)

    recorder = FakeExecutor(run=False)
    monkeypatch.setattr(alert_webhook, "_executor", lambda: recorder)
    cutoff = datetime(1991, 1, 1, tzinfo=timezone.utc)
    # 库里别的残留卡住运行（started_at 为空的排在最前）会先占名额：先数出来，断言按它扣减
    db = SessionLocal()
    try:
        others = db.execute(text(
            "SELECT count(*) FROM runs r WHERE r.status = 'running' "
            "AND (r.started_at < :cutoff OR r.started_at IS NULL) AND r.id <> ALL(:ids) "
            "AND NOT EXISTS (SELECT 1 FROM alert_events a WHERE a.rule = 'run_stuck' AND a.dedupe_key = r.id::text)"),
            {"cutoff": cutoff, "ids": run_ids}).scalar()
    finally:
        db.close()
    assert alerts.raise_stuck_runs(cutoff) == 20
    assert len(recorder.submitted) == 20
    db = SessionLocal()
    try:
        count = db.query(AlertEvent).filter(AlertEvent.rule == "run_stuck",
                                            AlertEvent.dedupe_key.in_([str(i) for i in run_ids])).count()
        assert count == max(0, 20 - others)
    finally:
        db.close()
        client.delete(f"/api/v1/workflows/{workflow_id}", headers=auth_headers)
