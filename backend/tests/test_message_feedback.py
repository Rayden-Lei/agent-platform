"""助手回答的赞 / 踩（docs/15 CH-09）：upsert 幂等、原因白名单、归属隔离、级联删除与管理面列表。"""
import uuid

import pytest

from app.db.models import Conversation, Message, MessageFeedback
from app.db.session import SessionLocal

CONV = "/api/v1/conversations"


def _uid() -> str:
    return uuid.uuid4().hex[:6]


@pytest.fixture
def agent(client, auth_headers):
    model = client.post("/api/v1/models", headers=auth_headers, json={
        "name": "pytest-feedback-model-" + _uid(), "provider": "openai", "api_base": "http://upstream.test/v1",
        "api_key": "sk-test", "model_name": "x", "default_params": {},
    }).json()
    row = client.post("/api/v1/agents", headers=auth_headers, json={
        "name": "pytest-feedback-agent-" + _uid(), "description": "", "system_prompt": "你是助手", "model_id": model["id"],
    }).json()
    yield {"model_id": model["id"], "agent_id": row["id"]}
    client.delete(f"/api/v1/agents/{row['id']}", headers=auth_headers)
    client.delete(f"/api/v1/models/{model['id']}", headers=auth_headers)


@pytest.fixture
def api_key(client, auth_headers, agent):
    r = client.post("/api/v1/api-keys", headers=auth_headers, json={"name": "pytest-feedback-key-" + _uid(), "agent_ids": [agent["agent_id"]]})
    assert r.status_code == 200, r.text
    row = r.json()
    yield row
    client.delete(f"/api/v1/api-keys/{row['id']}", headers=auth_headers)


def _admin(client, auth_headers) -> dict:
    return client.get("/api/v1/auth/me", headers=auth_headers).json()


def _conversation(agent_id: int, user_id: int, *, channel: str = "ui", api_key_id: int | None = None,
                  end_user: str | None = None) -> int:
    db = SessionLocal()
    try:
        conv = Conversation(kind="agent", agent_id=agent_id, user_id=user_id, channel=channel,
                            api_key_id=api_key_id, end_user=end_user, title="反馈会话")
        db.add(conv)
        db.commit()
        db.refresh(conv)
        return conv.id
    finally:
        db.close()


def _message(conversation_id: int, role: str, content: str = "内容") -> int:
    db = SessionLocal()
    try:
        m = Message(conversation_id=conversation_id, role=role, content=content)
        db.add(m)
        db.commit()
        db.refresh(m)
        return m.id
    finally:
        db.close()


def _pair(agent_id: int, user_id: int) -> tuple[int, int, int]:
    cid = _conversation(agent_id, user_id)
    return cid, _message(cid, "user", "问题"), _message(cid, "assistant", "回答")


def _url(cid: int, mid: int) -> str:
    return f"{CONV}/{cid}/messages/{mid}/feedback"


def _feedback_count(message_id: int) -> int:
    db = SessionLocal()
    try:
        return db.query(MessageFeedback).filter(MessageFeedback.message_id == message_id).count()
    finally:
        db.close()


def test_like_then_dislike_updates_same_row(client, auth_headers, agent):
    admin = _admin(client, auth_headers)
    cid, _, answer = _pair(agent["agent_id"], admin["id"])

    r = client.put(_url(cid, answer), headers=auth_headers, json={"rating": "like", "reasons": ["accurate", "helpful"], "comment": "好"})
    assert r.status_code == 200, r.text
    assert r.json() == {"rating": "like", "reasons": ["accurate", "helpful"], "comment": "好"}

    r = client.put(_url(cid, answer), headers=auth_headers, json={"rating": "dislike", "reasons": ["inaccurate", "irrelevant"]})
    assert r.status_code == 200, r.text
    assert r.json()["rating"] == "dislike"
    db = SessionLocal()
    try:
        rows = db.query(MessageFeedback).filter(MessageFeedback.message_id == answer).all()
        assert len(rows) == 1 and rows[0].rating == "dislike" and rows[0].reasons == ["inaccurate", "irrelevant"]
        assert rows[0].comment is None
    finally:
        db.close()


def test_same_request_replay_does_not_add_row(client, auth_headers, agent):
    admin = _admin(client, auth_headers)
    cid, _, answer = _pair(agent["agent_id"], admin["id"])
    body = {"rating": "like", "reasons": ["accurate"], "comment": "很有用"}
    assert client.put(_url(cid, answer), headers=auth_headers, json=body).status_code == 200
    assert client.put(_url(cid, answer), headers=auth_headers, json=body).status_code == 200
    assert _feedback_count(answer) == 1


def test_cannot_rate_user_message(client, auth_headers, agent):
    admin = _admin(client, auth_headers)
    cid, question, _ = _pair(agent["agent_id"], admin["id"])
    r = client.put(_url(cid, question), headers=auth_headers, json={"rating": "like"})
    assert r.status_code == 400 and r.json()["detail"] == "只能评价助手的回答"


@pytest.mark.parametrize("body", [
    {"rating": "like", "reasons": ["inaccurate"]},
    {"rating": "dislike", "reasons": ["accurate"]},
    {"rating": "dislike", "reasons": ["foo"]},
    {"rating": "meh"},
])
def test_invalid_reasons_or_rating_422(client, auth_headers, agent, body):
    admin = _admin(client, auth_headers)
    cid, _, answer = _pair(agent["agent_id"], admin["id"])
    assert client.put(_url(cid, answer), headers=auth_headers, json=body).status_code == 422


def test_comment_over_500_is_422(client, auth_headers, agent):
    admin = _admin(client, auth_headers)
    cid, _, answer = _pair(agent["agent_id"], admin["id"])
    r = client.put(_url(cid, answer), headers=auth_headers, json={"rating": "dislike", "comment": "x" * 501})
    assert r.status_code == 422


def test_other_callers_message_is_404(client, auth_headers, caller_headers, agent):
    admin = _admin(client, auth_headers)
    caller = client.get("/api/v1/auth/me", headers=caller_headers).json()
    my_cid, _, my_answer = _pair(agent["agent_id"], admin["id"])
    their_cid, _, their_answer = _pair(agent["agent_id"], caller["id"])

    assert client.put(_url(their_cid, their_answer), headers=auth_headers, json={"rating": "like"}).status_code == 404
    # 消息不属于该会话同样 404（不暴露别的消息是否存在）
    assert client.put(_url(my_cid, their_answer), headers=auth_headers, json={"rating": "like"}).status_code == 404
    assert client.delete(_url(my_cid, their_answer), headers=auth_headers).status_code == 404


def test_delete_feedback_twice_is_ok(client, auth_headers, agent):
    admin = _admin(client, auth_headers)
    cid, _, answer = _pair(agent["agent_id"], admin["id"])
    assert client.put(_url(cid, answer), headers=auth_headers, json={"rating": "like"}).status_code == 200
    assert client.delete(_url(cid, answer), headers=auth_headers).status_code == 200
    assert client.delete(_url(cid, answer), headers=auth_headers).status_code == 200
    assert _feedback_count(answer) == 0


def test_message_list_carries_feedback(client, auth_headers, agent):
    admin = _admin(client, auth_headers)
    cid, question, answer = _pair(agent["agent_id"], admin["id"])
    assert client.put(_url(cid, answer), headers=auth_headers, json={"rating": "like", "reasons": ["well_formatted"]}).status_code == 200

    rows = client.get(f"{CONV}/{cid}/messages", headers=auth_headers).json()
    by_id = {m["id"]: m for m in rows}
    assert by_id[answer]["feedback"] == {"rating": "like", "reasons": ["well_formatted"], "comment": None}
    assert by_id[question]["feedback"] is None


def test_deleting_conversation_cascades_feedback(client, auth_headers, agent):
    admin = _admin(client, auth_headers)
    cid, _, answer = _pair(agent["agent_id"], admin["id"])
    assert client.put(_url(cid, answer), headers=auth_headers, json={"rating": "like"}).status_code == 200
    assert client.delete(f"{CONV}/{cid}", headers=auth_headers).status_code == 200
    assert _feedback_count(answer) == 0


def test_agent_feedback_list_filters_and_roles(client, auth_headers, caller_headers, agent, api_key):
    admin = _admin(client, auth_headers)
    cid, _, answer = _pair(agent["agent_id"], admin["id"])
    answer2 = _message(cid, "assistant", "第二个回答")
    assert client.put(_url(cid, answer), headers=auth_headers, json={"rating": "like", "reasons": ["helpful"]}).status_code == 200
    assert client.put(_url(cid, answer2), headers=auth_headers, json={"rating": "dislike", "reasons": ["incomplete"]}).status_code == 200

    r = client.get(f"/api/v1/agents/{agent['agent_id']}/feedbacks", headers=auth_headers)
    assert r.status_code == 200, r.text
    page = r.json()
    assert page["total"] == 2
    item = page["items"][0]
    assert item["answer_excerpt"] and item["rater"] == admin["username"] and item["conversation_id"] == cid

    liked = client.get(f"/api/v1/agents/{agent['agent_id']}/feedbacks", headers=auth_headers, params={"rating": "like"}).json()
    assert liked["total"] == 1 and liked["items"][0]["rating"] == "like"
    disliked = client.get(f"/api/v1/agents/{agent['agent_id']}/feedbacks", headers=auth_headers, params={"rating": "dislike"}).json()
    assert disliked["total"] == 1 and disliked["items"][0]["rating"] == "dislike"

    assert client.get(f"/api/v1/agents/{agent['agent_id']}/feedbacks", headers=caller_headers).status_code == 403
    assert client.get(f"/api/v1/agents/{agent['agent_id']}/feedbacks",
                      headers={"Authorization": "Bearer " + api_key["key"]}).status_code == 403


def test_api_key_other_end_user_feedback_404(client, auth_headers, agent, api_key):
    admin = _admin(client, auth_headers)
    cid = _conversation(agent["agent_id"], admin["id"], channel="api", api_key_id=api_key["id"], end_user="alice")
    answer = _message(cid, "assistant")
    headers = {"Authorization": "Bearer " + api_key["key"]}
    assert client.put(_url(cid, answer), headers=headers, params={"end_user": "bob"}, json={"rating": "like"}).status_code == 404
    assert client.put(_url(cid, answer), headers=headers, params={"end_user": "alice"}, json={"rating": "like"}).status_code == 200
