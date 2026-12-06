"""按 Key 的用量统计（docs/15 PB-13）：GET /stats/api-keys/{key_id}。

此前 Key 只有累计 used 与 last_used_at，看不出最近有没有在用、失败多不多、花了多少钱。
行级口径必须与 Key 管理接口一致：developer 只能看本人创建的 Key —— 统计接口若不校验，
拿到别人的 key_id 就能看到对方的调用量与成本，而且不会报任何错。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.db.models import Run, User
from app.db.session import SessionLocal


@pytest.fixture
def key(client, auth_headers, key_scope):
    r = client.post("/api/v1/api-keys", headers=auth_headers, json={"name": "pytest-key-usage-" + uuid.uuid4().hex[:6], "quota": 5, **key_scope})
    assert r.status_code == 200, r.text
    yield r.json()
    client.delete(f"/api/v1/api-keys/{r.json()['id']}", headers=auth_headers)


@pytest.fixture
def seeded_runs(key):
    """该 Key 今天 2 成功 1 失败（各带 token 与成本）、30 天前 1 条（窗口外）；另有 1 条不属于该 Key 的运行。"""
    db = SessionLocal()
    owner = db.query(User).filter(User.username == "admin").first()
    now = datetime.now(timezone.utc)

    def _run(status: str, started_at: datetime, api_key_id: int | None, tokens: int, cost: float) -> Run:
        return Run(run_type="workflow", user_id=owner.id, status=status, started_at=started_at, finished_at=started_at,
                   latency_ms=100, input={}, output={}, source="api_key" if api_key_id else "ui", api_key_id=api_key_id,
                   token_usage={"prompt_tokens": tokens - 2, "completion_tokens": 2, "total_tokens": tokens}, cost=cost)

    runs = [_run("success", now, key["id"], 12, 0.01), _run("success", now, key["id"], 22, 0.02),
            _run("failed", now, key["id"], 0, 0.0), _run("success", now - timedelta(days=30), key["id"], 100, 1.0),
            _run("success", now, None, 1000, 9.0)]
    db.add_all(runs)
    db.commit()
    ids = [r.id for r in runs]
    db.close()
    yield
    db = SessionLocal()
    try:
        db.query(Run).filter(Run.id.in_(ids)).delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()


def test_key_usage_sums_only_this_key_within_window(client, auth_headers, key, seeded_runs):
    body = client.get(f"/api/v1/stats/api-keys/{key['id']}", headers=auth_headers, params={"days": 7}).json()
    assert body["api_key_id"] == key["id"] and body["days"] == 7 and len(body["items"]) == 7
    summary = body["summary"]
    # 窗口内只有今天的 3 条（30 天前那条、别的 Key / 界面发起的都不算）
    assert (summary["total"], summary["success"], summary["failed"]) == (3, 2, 1)
    assert summary["total_tokens"] == 34 and summary["cost"] == pytest.approx(0.03)
    assert summary["success_rate"] == pytest.approx(2 / 3, abs=1e-4)
    assert body["items"][-1]["total"] == 3 and sum(day["total"] for day in body["items"]) == 3


def test_developer_cannot_see_other_users_key_usage(client, auth_headers, key):
    """developer 看别人创建的 Key：404（与 Key 管理接口同一口径，不暴露存在性）。"""
    username = "pytest-usage-dev-" + uuid.uuid4().hex[:6]
    created = client.post("/api/v1/users", headers=auth_headers, json={"username": username, "password": "dev12345", "role": "developer"})
    assert created.status_code == 200, created.text
    try:
        token = client.post("/api/v1/auth/login", json={"username": username, "password": "dev12345"}).json()["token"]
        r = client.get(f"/api/v1/stats/api-keys/{key['id']}", headers={"Authorization": "Bearer " + token})
        assert r.status_code == 404 and r.json()["detail"] == "API Key 不存在"
    finally:
        client.delete(f"/api/v1/users/{created.json()['id']}", headers=auth_headers)


def test_key_usage_unknown_key_404_and_caller_403(client, auth_headers, caller_headers, key):
    assert client.get("/api/v1/stats/api-keys/2000000001", headers=auth_headers).status_code == 404
    assert client.get(f"/api/v1/stats/api-keys/{key['id']}", headers=caller_headers).status_code == 403
