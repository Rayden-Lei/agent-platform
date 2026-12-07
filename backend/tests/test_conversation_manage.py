"""会话管理（docs/15 CH-11）：重命名 / 置顶 / 批量删除 / 导出，以及 API Key 与登录的归属隔离。"""
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

import pytest

from app.db.models import Conversation, Message
from app.db.session import SessionLocal
from app.services import conversation_service

CONV = "/api/v1/conversations"


def _uid() -> str:
    return uuid.uuid4().hex[:6]


@pytest.fixture
def agent(client, auth_headers):
    """建一个智能体（不需要发布：会话归属只要 agent_id 存在即可），结束删掉模型与智能体。"""
    model = client.post("/api/v1/models", headers=auth_headers, json={
        "name": "pytest-conv-manage-model-" + _uid(), "provider": "openai", "api_base": "http://upstream.test/v1",
        "api_key": "sk-test", "model_name": "x", "default_params": {},
    }).json()
    row = client.post("/api/v1/agents", headers=auth_headers, json={
        "name": "pytest-conv-manage-agent-" + _uid(), "description": "", "system_prompt": "你是助手", "model_id": model["id"],
    }).json()
    yield {"model_id": model["id"], "agent_id": row["id"]}
    client.delete(f"/api/v1/agents/{row['id']}", headers=auth_headers)
    client.delete(f"/api/v1/models/{model['id']}", headers=auth_headers)


@pytest.fixture
def api_key(client, auth_headers, agent):
    r = client.post("/api/v1/api-keys", headers=auth_headers, json={"name": "pytest-conv-manage-key-" + _uid(), "agent_ids": [agent["agent_id"]]})
    assert r.status_code == 200, r.text
    row = r.json()
    yield row
    client.delete(f"/api/v1/api-keys/{row['id']}", headers=auth_headers)


def _admin_id(client, auth_headers) -> int:
    return client.get("/api/v1/auth/me", headers=auth_headers).json()["id"]


def _conversation(agent_id: int, user_id: int, *, title: str = "会话", channel: str = "ui",
                  api_key_id: int | None = None, end_user: str | None = None,
                  updated_at: datetime | None = None) -> int:
    db = SessionLocal()
    try:
        conv = Conversation(kind="agent", agent_id=agent_id, user_id=user_id, channel=channel,
                            api_key_id=api_key_id, end_user=end_user, title=title)
        if updated_at is not None:
            conv.created_at = updated_at
            conv.updated_at = updated_at
        db.add(conv)
        db.commit()
        db.refresh(conv)
        return conv.id
    finally:
        db.close()


def _messages(conversation_id: int, *items: tuple[str, str, list | None]) -> list[int]:
    db = SessionLocal()
    try:
        ids = []
        for role, content, citations in items:
            m = Message(conversation_id=conversation_id, role=role, content=content, citations=citations or [])
            db.add(m)
            db.flush()
            ids.append(m.id)
        db.commit()
        return ids
    finally:
        db.close()


def _ids(client, headers, agent_id: int, **params) -> list[int]:
    r = client.get(CONV, headers=headers, params={"kind": "agent", "target_id": agent_id, "page_size": 100, **params})
    assert r.status_code == 200, r.text
    return [c["id"] for c in r.json()["items"]]


def test_rename_records_user_title_and_keeps_updated_at(client, auth_headers, agent):
    admin = _admin_id(client, auth_headers)
    cid = _conversation(agent["agent_id"], admin, title="旧标题", updated_at=datetime.now(timezone.utc) - timedelta(hours=2))
    before = client.get(f"{CONV}/{cid}", headers=auth_headers).json()["updated_at"]

    r = client.put(f"{CONV}/{cid}", headers=auth_headers, json={"title": "  新标题  "})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["title"] == "新标题" and body["pinned"] is False and body["pinned_at"] is None
    assert body["updated_at"] == before  # 改名不把会话顶到"最近活跃"最前
    db = SessionLocal()
    try:
        assert db.get(Conversation, cid).title_source == "user"
    finally:
        db.close()
    assert client.get(f"{CONV}/{cid}", headers=auth_headers).json()["title"] == "新标题"


@pytest.mark.parametrize("body", [{"title": "   "}, {"title": "x" * 101}, {}])
def test_bad_title_or_empty_patch_is_422(client, auth_headers, agent, body):
    admin = _admin_id(client, auth_headers)
    cid = _conversation(agent["agent_id"], admin)
    assert client.put(f"{CONV}/{cid}", headers=auth_headers, json=body).status_code == 422


def test_other_callers_conversation_is_404(client, auth_headers, caller_headers, agent):
    admin = _admin_id(client, auth_headers)
    other = client.get("/api/v1/auth/me", headers=caller_headers).json()["id"]
    mine = _conversation(agent["agent_id"], admin)
    theirs = _conversation(agent["agent_id"], other)

    assert client.put(f"{CONV}/{theirs}", headers=auth_headers, json={"title": "偷改"}).status_code == 404
    assert client.get(f"{CONV}/{theirs}/export", headers=auth_headers).status_code == 404
    assert client.delete(f"{CONV}/{theirs}", headers=auth_headers).status_code == 404
    # 批量删除：别人的 id 记失败、不删；自己的照常删
    r = client.post(f"{CONV}/batch", headers=auth_headers, json={"ids": [mine, theirs], "action": "delete"})
    assert r.status_code == 200, r.text
    result = r.json()
    assert result["succeeded"] == [mine] and [x["id"] for x in result["failed"]] == [theirs]
    db = SessionLocal()
    try:
        assert db.get(Conversation, theirs) is not None and db.get(Conversation, mine) is None
    finally:
        db.close()


def test_api_key_cannot_touch_other_end_users_conversation(client, auth_headers, agent, api_key):
    admin = _admin_id(client, auth_headers)
    cid = _conversation(agent["agent_id"], admin, channel="api", api_key_id=api_key["id"], end_user="alice")
    headers = {"Authorization": "Bearer " + api_key["key"]}

    for method, url, kwargs in (
        ("put", f"{CONV}/{cid}", {"json": {"title": "偷改"}, "params": {"end_user": "bob"}}),
        ("get", f"{CONV}/{cid}/export", {"params": {"end_user": "bob"}}),
        ("delete", f"{CONV}/{cid}", {"params": {"end_user": "bob"}}),
    ):
        r = getattr(client, method)(url, headers=headers, **kwargs)
        assert r.status_code == 404, (method, r.text)
    # 同一 Key 且 end_user 一致才是本人
    ok = client.put(f"{CONV}/{cid}", headers=headers, params={"end_user": "alice"}, json={"title": "本人改的"})
    assert ok.status_code == 200 and ok.json()["title"] == "本人改的"


def test_pinned_sorts_first_and_unpin_restores(client, auth_headers, agent):
    admin = _admin_id(client, auth_headers)
    now = datetime.now(timezone.utc)
    old = _conversation(agent["agent_id"], admin, title="旧", updated_at=now - timedelta(hours=2))
    mid = _conversation(agent["agent_id"], admin, title="中", updated_at=now - timedelta(hours=1))
    new = _conversation(agent["agent_id"], admin, title="新", updated_at=now)
    assert _ids(client, auth_headers, agent["agent_id"]) == [new, mid, old]

    r = client.put(f"{CONV}/{old}", headers=auth_headers, json={"pinned": True})
    assert r.status_code == 200 and r.json()["pinned"] is True and r.json()["pinned_at"]
    assert _ids(client, auth_headers, agent["agent_id"]) == [old, new, mid]

    r = client.put(f"{CONV}/{old}", headers=auth_headers, json={"pinned": False})
    assert r.status_code == 200 and r.json()["pinned"] is False and r.json()["pinned_at"] is None
    assert _ids(client, auth_headers, agent["agent_id"]) == [new, mid, old]


def test_export_markdown_and_json(client, auth_headers, agent):
    admin = _admin_id(client, auth_headers)
    cid = _conversation(agent["agent_id"], admin, title="导出会话")
    _messages(cid, ("user", "你好", None), ("assistant", "这是回答", [{"doc_name": "手册.md", "content": "片段"}]))
    encoded = quote("导出会话.md", safe="")

    md = client.get(f"{CONV}/{cid}/export", headers=auth_headers)
    assert md.status_code == 200, md.text
    assert md.headers["content-type"].startswith("text/markdown")
    disposition = md.headers["content-disposition"]
    assert f'filename="conversation-{cid}.md"' in disposition and f"filename*=UTF-8''{encoded}" in disposition
    assert "# 导出会话" in md.text and "### 用户 ·" in md.text and "### 助手 ·" in md.text
    assert "这是回答" in md.text and "引用文档：手册.md" in md.text

    js = client.get(f"{CONV}/{cid}/export", headers=auth_headers, params={"format": "json"})
    assert js.status_code == 200, js.text
    assert f"filename*=UTF-8''{quote('导出会话.json', safe='')}" in js.headers["content-disposition"]
    body = js.json()
    assert body["conversation"]["id"] == cid and body["conversation"]["pinned"] is False
    assert [m["role"] for m in body["messages"]] == ["user", "assistant"]
    assert body["messages"][1]["citations"][0]["doc_name"] == "手册.md"


def test_export_over_limit_is_400(client, auth_headers, agent, monkeypatch):
    admin = _admin_id(client, auth_headers)
    cid = _conversation(agent["agent_id"], admin)
    _messages(cid, ("user", "一", None), ("assistant", "二", None))
    monkeypatch.setattr(conversation_service, "EXPORT_MAX_MESSAGES", 1)
    r = client.get(f"{CONV}/{cid}/export", headers=auth_headers)
    assert r.status_code == 400 and "无法导出" in r.json()["detail"]


def test_batch_action_must_be_delete(client, auth_headers, agent):
    admin = _admin_id(client, auth_headers)
    cid = _conversation(agent["agent_id"], admin)
    assert client.post(f"{CONV}/batch", headers=auth_headers, json={"ids": [cid], "action": "archive"}).status_code == 422
