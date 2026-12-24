"""开场白与开场问题（docs/15 AG-06，FR-053）。

验收口径：保存只改草稿，发布后调用者与分享访客才看得到；开场白只展示，不写消息表、不进模型上下文（D-24）；
开场问题 7 条、单条 101 字、开场白 2001 字都 422。模型换成桩，不发网络请求。
"""
import json
import uuid

import pytest

from app.db.models import Agent, AgentVersion
from app.db.session import SessionLocal
from app.runtime.agent_config import normalize_snapshot
from app.services import chat_service
from tests.fakes import AnswerModel

OPENING = "你好，我是**差旅助手**，可以帮你查标准、算报销。"
QUESTIONS = ["一线城市住宿标准是多少？", "怎么提交报销？", "机票能订商务舱吗？"]
UNSET = {"opening_statement": "", "starter_questions": [], "allow_attachments": False, "history_messages": None, "max_tool_iterations": None, "suggested_questions": False}


def _config(**changes) -> dict:
    """接口返回的对话侧配置：键总是齐全的，没提到的取默认。"""
    return {**UNSET, **changes}


def _uid() -> str:
    return uuid.uuid4().hex[:6]


@pytest.fixture
def model(client, auth_headers):
    r = client.post("/api/v1/models", headers=auth_headers, json={
        "name": "pytest-opening-model-" + _uid(), "provider": "openai", "api_base": "http://upstream.test/v1",
        "api_key": "sk-test", "model_name": "x", "default_params": {},
    })
    assert r.status_code == 200, r.text
    yield r.json()
    client.delete(f"/api/v1/models/{r.json()['id']}", headers=auth_headers)


@pytest.fixture
def cleanup_agents(client, auth_headers, model):
    created: list[int] = []
    yield created
    for aid in created:
        client.delete(f"/api/v1/agents/{aid}", headers=auth_headers)


def _payload(model: dict, **changes) -> dict:
    return {"name": "pytest-opening-" + _uid(), "description": "", "system_prompt": "你是助手", "model_id": model["id"], **changes}


@pytest.fixture
def agent(client, auth_headers, model, cleanup_agents):
    """已发布 v1，没配开场白。"""
    r = client.post("/api/v1/agents", headers=auth_headers, json=_payload(model))
    assert r.status_code == 200, r.text
    cleanup_agents.append(r.json()["id"])
    _publish(client, auth_headers, r.json()["id"])
    return _detail(client, auth_headers, r.json()["id"])


def _detail(client, auth_headers, agent_id: int) -> dict:
    return client.get(f"/api/v1/agents/{agent_id}", headers=auth_headers).json()


def _publish(client, auth_headers, agent_id: int) -> dict:
    r = client.post(f"/api/v1/agents/{agent_id}/publish", headers=auth_headers)
    assert r.status_code == 200, r.text
    return r.json()


def _save(client, auth_headers, agent_id: int, chat_config: dict):
    """整体覆盖草稿，只改对话侧配置。"""
    current = _detail(client, auth_headers, agent_id)
    keys = ("name", "description", "system_prompt", "model_id", "params", "kb_ids", "tool_ids", "skill_ids")
    body = {**{k: current[k] for k in keys}, "chat_config": chat_config, "expected_updated_at": current["updated_at"]}
    return client.put(f"/api/v1/agents/{agent_id}", headers=auth_headers, json=body)


def _available(client, auth_headers, agent_id: int) -> dict:
    """单个资料与列表两个入口必须给同一份内容，这里一起断言。"""
    one = client.get(f"/api/v1/agents/available/{agent_id}", headers=auth_headers).json()
    listed = client.get("/api/v1/agents/available", headers=auth_headers, params={"q": one["name"]}).json()["items"]
    assert [i for i in listed if i["id"] == agent_id] == [one]
    return {k: one[k] for k in ("opening_statement", "starter_questions")}


def _share_code(client, auth_headers, agent_id: int) -> str:
    r = client.put(f"/api/v1/agents/{agent_id}/share", headers=auth_headers, json={
        "is_enabled": True, "access_mode": "public", "expires_at": None, "rate_limit_per_minute": 20, "daily_message_limit": 1000,
        "visitor_daily_limit": 50, "allow_http_tools": False, "show_citations": True,
    })
    assert r.status_code == 200, r.text
    return r.json()["code"]


def _capture_llm(monkeypatch) -> list[str]:
    """模型换成桩，记下每次调用实际收到的全部消息正文（拼成一段文本，便于断言"出现过没有"）。"""
    seen: list[str] = []

    class Capturing(AnswerModel):
        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            seen.append("\n".join(str(m.content) for m in messages))
            return super()._generate(messages, stop, run_manager, **kwargs)

    monkeypatch.setattr(chat_service, "build_llm", lambda model, params=None: Capturing(messages=iter(["桩回答"])))
    return seen


def _events(resp) -> list[dict]:
    return [json.loads(p[6:]) for p in resp.text.split("\n\n") if p.startswith("data: ")]


def test_opening_reaches_callers_and_visitors_only_after_publish(client, auth_headers, agent):
    code = _share_code(client, auth_headers, agent["id"])
    saved = _save(client, auth_headers, agent["id"], {"opening_statement": OPENING, "starter_questions": QUESTIONS})
    assert saved.status_code == 200, saved.text
    assert saved.json()["chat_config"] == _config(opening_statement=OPENING, starter_questions=QUESTIONS)
    assert saved.json()["has_unpublished_changes"] is True
    # 发布之前：可对话列表、单个资料、分享页都还是线上旧内容（没配）
    empty = {"opening_statement": None, "starter_questions": []}
    assert _available(client, auth_headers, agent["id"]) == empty
    share = client.get(f"/api/v1/public/shares/{code}").json()
    assert {k: share[k] for k in empty} == empty
    # 发布之后三处一起生效
    assert _publish(client, auth_headers, agent["id"])["publish_result"] == "published"
    expected = {"opening_statement": OPENING, "starter_questions": QUESTIONS}
    assert _available(client, auth_headers, agent["id"]) == expected
    share = client.get(f"/api/v1/public/shares/{code}").json()
    assert {k: share[k] for k in expected} == expected


def test_opening_is_never_stored_as_message_nor_sent_to_model(client, auth_headers, agent, monkeypatch):
    _save(client, auth_headers, agent["id"], {"opening_statement": OPENING, "starter_questions": QUESTIONS})
    _publish(client, auth_headers, agent["id"])
    seen = _capture_llm(monkeypatch)
    first = client.post(f"/api/v1/agents/{agent['id']}/chat", headers=auth_headers, json={"message": QUESTIONS[0]})
    cid = _events(first)[-1]["conversation_id"]
    second = client.post(f"/api/v1/agents/{agent['id']}/chat", headers=auth_headers, json={"message": "接着说", "conversation_id": cid})
    assert _events(second)[-1]["type"] == "done", second.text
    messages = client.get(f"/api/v1/conversations/{cid}/messages", headers=auth_headers).json()
    assert [(m["role"], m["content"]) for m in messages] == [
        ("user", QUESTIONS[0]), ("assistant", "桩回答"), ("user", "接着说"), ("assistant", "桩回答"),
    ]
    assert len(seen) == 2 and QUESTIONS[0] in seen[1]  # 第二轮带上了历史，说明确实抓到了发给模型的内容
    assert all("差旅助手" not in text and QUESTIONS[1] not in text for text in seen)


@pytest.mark.parametrize("chat_config", [
    {"starter_questions": [f"问题{i}" for i in range(7)]},
    {"starter_questions": ["问" * 101]},
    {"opening_statement": "开" * 2001},
    {"opening_statement": None},
    {"starter_questions": [1]},
    {"opening": "写错键名"},
])
def test_invalid_chat_config_is_rejected_on_create_save_and_debug(client, auth_headers, model, agent, chat_config):
    assert client.post("/api/v1/agents", headers=auth_headers, json=_payload(model, chat_config=chat_config)).status_code == 422
    assert _save(client, auth_headers, agent["id"], chat_config).status_code == 422
    debug = client.post(f"/api/v1/agents/{agent['id']}/debug-chat", headers=auth_headers,
                        json={"message": "你好", "config_source": "inline", "config": _payload(model, chat_config=chat_config)})
    assert debug.status_code == 422
    assert _detail(client, auth_headers, agent["id"])["chat_config"] == UNSET  # 被拒的保存没有留下任何改动


def test_limits_are_inclusive_and_blank_or_duplicate_questions_do_not_count(client, auth_headers, agent):
    longest = "问" * 100
    questions = [f"  {longest}  ", "", "   ", "问题1", "问题1 ", "问题2", "问题3", "问题4", "问题5"]
    saved = _save(client, auth_headers, agent["id"], {"opening_statement": "\n" + "开" * 2000 + "\n", "starter_questions": questions})
    assert saved.status_code == 200, saved.text
    assert saved.json()["chat_config"] == _config(
        opening_statement="开" * 2000, starter_questions=[longest, "问题1", "问题2", "问题3", "问题4", "问题5"],
    )


def test_agents_and_versions_from_before_the_migration_show_no_changes(client, auth_headers, agent):
    """列默认值是 {}、早期快照没有 chat_config 键：两者都算"没配"，不能冒出"有未发布修改"，重复发布也不生成版本。"""
    db = SessionLocal()
    try:
        db.get(Agent, agent["id"]).chat_config = {}
        version = db.query(AgentVersion).filter(AgentVersion.agent_id == agent["id"]).one()
        version.snapshot = {k: v for k, v in version.snapshot.items() if k != "chat_config"}
        db.commit()
    finally:
        db.close()
    detail = _detail(client, auth_headers, agent["id"])
    assert detail["has_unpublished_changes"] is False and detail["chat_config"] == UNSET
    assert detail["live_snapshot"] == detail["draft_snapshot"]
    assert _available(client, auth_headers, agent["id"]) == {"opening_statement": None, "starter_questions": []}
    assert _publish(client, auth_headers, agent["id"])["publish_result"] == "unchanged"
    assert normalize_snapshot({})["chat_config"] == UNSET


def test_restore_rollback_and_duplicate_carry_the_opening(client, auth_headers, agent, cleanup_agents):
    first = _config(opening_statement=OPENING, starter_questions=QUESTIONS)
    _save(client, auth_headers, agent["id"], first)
    _publish(client, auth_headers, agent["id"])  # v2 = 有开场白
    _save(client, auth_headers, agent["id"], {})
    _publish(client, auth_headers, agent["id"])  # v3 = 清空
    assert _available(client, auth_headers, agent["id"])["opening_statement"] is None
    versions = {v["version"]: v for v in client.get(f"/api/v1/agents/{agent['id']}/versions", headers=auth_headers).json()["items"]}
    assert versions[2]["snapshot"]["chat_config"] == first and versions[3]["snapshot"]["chat_config"] == UNSET

    restored = client.post(f"/api/v1/agents/{agent['id']}/versions/{versions[2]['id']}/restore", headers=auth_headers).json()
    assert restored["chat_config"] == first and restored["has_unpublished_changes"] is True
    assert _available(client, auth_headers, agent["id"])["opening_statement"] is None  # 恢复只动草稿
    copy = client.post(f"/api/v1/agents/{agent['id']}/duplicate", headers=auth_headers).json()
    cleanup_agents.append(copy["id"])
    assert copy["chat_config"] == first and copy["status"] == "draft"

    rolled = client.post(f"/api/v1/agents/{agent['id']}/rollback/{versions[2]['id']}", headers=auth_headers).json()
    assert rolled["publish_result"] == "published"
    assert _available(client, auth_headers, agent["id"]) == {"opening_statement": OPENING, "starter_questions": QUESTIONS}
