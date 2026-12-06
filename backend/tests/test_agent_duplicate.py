"""复制智能体（AG-13，docs/15 第 4 批，FR-040）。

只复制**草稿配置**：不复制版本、会话、运行、分享与 API Key 作用域；副本是草稿态、名称加"副本"。
复制前走与新建同一套校验（引用不存在 / 模型停用 / 知识库不可见一律 400 或 404，不落库）。
"""
import uuid

import pytest

from app.config import settings
from app.db.models import Agent, AgentVersion, AuditLog
from app.db.session import SessionLocal


def _uid() -> str:
    return uuid.uuid4().hex[:6]


@pytest.fixture
def model(client, auth_headers):
    r = client.post("/api/v1/models", headers=auth_headers, json={
        "name": "pytest-dup-model-" + _uid(), "provider": "openai", "api_base": "http://upstream.test/v1",
        "api_key": "sk-test", "model_name": "x", "default_params": {},
    })
    assert r.status_code == 200, r.text
    yield r.json()
    client.delete(f"/api/v1/models/{r.json()['id']}", headers=auth_headers)


@pytest.fixture
def agents_cleanup(client, auth_headers):
    created: list[int] = []
    yield created
    for aid in created:
        client.delete(f"/api/v1/agents/{aid}", headers=auth_headers)


@pytest.fixture
def make_agent(client, auth_headers, model, agents_cleanup):
    """建一个智能体并登记清理。publish=True 时顺带发一版（用于验"副本不继承线上状态"）。"""

    def _make(name: str | None = None, publish: bool = False, **extra) -> dict:
        body = {"name": name or "pytest-dup-" + _uid(), "description": "原始描述",
                "system_prompt": "原始提示词", "model_id": model["id"], "params": {}, **extra}
        r = client.post("/api/v1/agents", headers=auth_headers, json=body)
        assert r.status_code == 200, r.text
        agents_cleanup.append(r.json()["id"])
        if publish:
            assert client.post(f"/api/v1/agents/{r.json()['id']}/publish", headers=auth_headers).status_code == 200
        return client.get(f"/api/v1/agents/{r.json()['id']}", headers=auth_headers).json()

    return _make


def _duplicate(client, headers, agent_id: int):
    return client.post(f"/api/v1/agents/{agent_id}/duplicate", headers=headers)


def _versions(agent_id: int) -> list[int]:
    db = SessionLocal()
    try:
        return [v.version for v in db.query(AgentVersion).filter(AgentVersion.agent_id == agent_id).order_by(AgentVersion.version)]
    finally:
        db.close()


def test_duplicate_copies_draft_config_and_stays_draft(client, auth_headers, make_agent, agents_cleanup):
    """副本的草稿字段与原件一致，名称加"副本"，状态是草稿，没有版本行；原件不变。"""
    src = make_agent(publish=True, kb_ids=[], tool_ids=[])
    src_id = src["id"]
    before = client.get(f"/api/v1/agents/{src_id}", headers=auth_headers).json()

    r = _duplicate(client, auth_headers, src_id)
    assert r.status_code == 200, r.text
    copy = r.json()
    agents_cleanup.append(copy["id"])

    # 草稿字段一致（除名称）
    assert copy["name"] == before["name"] + " 副本"
    assert copy["description"] == before["description"]
    assert copy["system_prompt"] == before["system_prompt"]
    assert copy["model_id"] == before["model_id"]
    assert copy["params"] == before["params"]
    assert copy["kb_ids"] == before["kb_ids"]
    assert copy["tool_ids"] == before["tool_ids"]
    assert copy["skill_ids"] == before["skill_ids"]
    assert copy["prompt_template_id"] == before["prompt_template_id"]
    assert copy["prompt_template_version"] == before["prompt_template_version"]
    assert copy["prompt_variables"] == before["prompt_variables"]

    # 副本是草稿态：没发布过、版本号 1、没有版本行
    assert copy["status"] == "draft"
    assert copy["version"] == 1
    assert copy["published_version"] is None and copy["published_at"] is None
    assert _versions(copy["id"]) == []
    # 原件的线上状态不受影响
    after = client.get(f"/api/v1/agents/{src_id}", headers=auth_headers).json()
    assert after["status"] == "published" and after["published_version"] == 1
    assert after["name"] == before["name"]
    assert _versions(src_id) == [1]


def test_duplicate_carries_bound_kbs_tools_and_params(client, auth_headers, make_agent, agents_cleanup):
    """绑定与参数非空时逐项带到副本。上一条用例里这几项都是空的，漏复制也会因 [] == [] 而通过。"""
    embed = client.post("/api/v1/embedding-models", headers=auth_headers, json={
        "name": "pytest-dup-embed-" + _uid(), "provider": "openai", "api_base": "https://pytest.invalid/v1",
        "api_key": "pytest-key", "model_name": "pytest-embed-model", "dim": settings.EMBEDDING_DIM,
    })
    assert embed.status_code == 200, embed.text
    kb = client.post("/api/v1/knowledge-bases", headers=auth_headers, json={
        "name": "pytest-dup-kb-" + _uid(), "description": "", "embedding_model_id": embed.json()["id"],
        "chunk_size": 200, "chunk_overlap": 0,
    })
    assert kb.status_code == 200, kb.text
    tool = client.post("/api/v1/tools", headers=auth_headers, json={
        "name": "pytest-dup-tool-" + _uid(), "description": "", "type": "builtin", "config": {}, "timeout": 30,
    })
    assert tool.status_code == 200, tool.text
    try:
        src = make_agent(kb_ids=[kb.json()["id"]], tool_ids=[tool.json()["id"]], params={"temperature": 0.3, "max_tokens": 512})
        r = _duplicate(client, auth_headers, src["id"])
        assert r.status_code == 200, r.text
        copy = r.json()
        agents_cleanup.append(copy["id"])
        assert copy["kb_ids"] == [kb.json()["id"]]
        assert copy["tool_ids"] == [tool.json()["id"]]
        assert copy["params"] == src["params"] and copy["params"]["max_tokens"] == 512
    finally:
        for aid in list(agents_cleanup):
            client.delete(f"/api/v1/agents/{aid}", headers=auth_headers)
        agents_cleanup.clear()
        client.delete(f"/api/v1/tools/{tool.json()['id']}", headers=auth_headers)
        client.delete(f"/api/v1/knowledge-bases/{kb.json()['id']}", headers=auth_headers)
        client.delete(f"/api/v1/embedding-models/{embed.json()['id']}", headers=auth_headers)


def test_duplicate_long_name_is_truncated_to_128(client, auth_headers, make_agent, agents_cleanup):
    """原名 128 字时：截原名、加后缀，总长仍 ≤128（agents.name 列宽）。"""
    long_name = "字" * 128
    src = make_agent(name=long_name)
    r = _duplicate(client, auth_headers, src["id"])
    assert r.status_code == 200, r.text
    copy = r.json()
    agents_cleanup.append(copy["id"])
    assert len(copy["name"]) <= 128
    assert copy["name"].endswith(" 副本")
    assert copy["name"] == "字" * 125 + " 副本"


def test_duplicate_keeps_prompt_template_fields_without_rerendering(client, auth_headers, model, agents_cleanup):
    """绑了提示词模板时：模板三字段原样保留，system_prompt 原样复制（不重新渲染）。"""
    tpl = client.post("/api/v1/prompt-templates", headers=auth_headers, json={
        "name": "pytest-dup-tpl-" + _uid(), "content": "你是{{role}}，语气{{tone}}。",
        "variables": [{"name": "role", "required": True}, {"name": "tone", "default": "友好"}],
    })
    assert tpl.status_code == 200, tpl.text
    tpl_id = tpl.json()["id"]
    try:
        r = client.post("/api/v1/agents", headers=auth_headers, json={
            "name": "pytest-dup-tpl-agent-" + _uid(), "description": "", "model_id": model["id"], "params": {},
            "prompt_template_id": tpl_id, "prompt_variables": {"role": "客服"},
        })
        assert r.status_code == 200, r.text
        src_id = r.json()["id"]
        agents_cleanup.append(src_id)
        assert r.json()["system_prompt"] == "你是客服，语气友好。"

        dup = _duplicate(client, auth_headers, src_id)
        assert dup.status_code == 200, dup.text
        copy = dup.json()
        agents_cleanup.append(copy["id"])
        assert copy["system_prompt"] == "你是客服，语气友好。"  # 原样复制，不重新渲染
        assert copy["prompt_template_id"] == tpl_id
        assert copy["prompt_template_version"] == r.json()["prompt_template_version"]
        assert copy["prompt_variables"] == {"role": "客服"}
    finally:
        client.delete(f"/api/v1/prompt-templates/{tpl_id}", headers=auth_headers)


def test_duplicate_not_found_returns_404(client, auth_headers):
    r = _duplicate(client, auth_headers, 999999999)
    assert r.status_code == 404 and r.json()["detail"] == "智能体不存在"


def test_caller_and_api_key_are_forbidden(client, auth_headers, caller_headers, make_agent):
    """管理接口对 caller 与 API Key 都是 403（与本模块其他接口同一口径）。"""
    src = make_agent()
    assert _duplicate(client, caller_headers, src["id"]).status_code == 403
    key = client.post("/api/v1/api-keys", headers=auth_headers, json={
        "name": "pytest-dup-key-" + _uid(), "quota": 5, "agent_ids": [src["id"]],
    }).json()
    try:
        r = _duplicate(client, {"Authorization": "Bearer " + key["key"]}, src["id"])
        assert r.status_code == 403
    finally:
        client.delete(f"/api/v1/api-keys/{key['id']}", headers=auth_headers)


def test_developer_cannot_duplicate_agent_bound_to_hidden_kb(client, auth_headers, model, agents_cleanup):
    """developer 复制绑了"仅管理员可见"知识库的智能体 → 400 且不落库。"""
    embedding_model = client.post("/api/v1/embedding-models", headers=auth_headers, json={
        "name": "pytest-embed-" + _uid(), "provider": "openai", "api_base": "https://pytest.invalid/v1",
        "api_key": "pytest-key", "model_name": "pytest-embed-model", "dim": settings.EMBEDDING_DIM,
    })
    assert embedding_model.status_code == 200, embedding_model.text
    embed_id = embedding_model.json()["id"]
    kb = client.post("/api/v1/knowledge-bases", headers=auth_headers, json={
        "name": "pytest-dup-kb-" + _uid(), "description": "", "embedding_model_id": embed_id,
        "chunk_size": 200, "chunk_overlap": 20, "is_public": False, "visible_roles": ["admin"],
    })
    assert kb.status_code == 200, kb.text
    kb_id = kb.json()["id"]

    username = "pytest-dup-dev-" + _uid()
    created = client.post("/api/v1/users", headers=auth_headers, json={"username": username, "password": "dev12345", "role": "developer"})
    assert created.status_code == 200, created.text
    dev_headers = {"Authorization": "Bearer " + client.post("/api/v1/auth/login", json={"username": username, "password": "dev12345"}).json()["token"]}
    try:
        src = client.post("/api/v1/agents", headers=auth_headers, json={
            "name": "pytest-dup-hidden-" + _uid(), "description": "", "system_prompt": "x", "model_id": model["id"],
            "params": {}, "kb_ids": [kb_id],
        })
        assert src.status_code == 200, src.text
        src_id = src.json()["id"]
        agents_cleanup.append(src_id)

        r = _duplicate(client, dev_headers, src_id)
        assert r.status_code == 400, r.text
        assert r.json()["detail"] == f"知识库不存在：{kb_id}"

        # 不落库：没有任何以原名加"副本"命名的智能体
        listed = client.get("/api/v1/agents", headers=auth_headers, params={"q": src.json()["name"]}).json()
        assert [a["name"] for a in listed["items"]] == [src.json()["name"]]
        db = SessionLocal()
        try:
            copies = db.query(Agent).filter(Agent.name == src.json()["name"] + " 副本").count()
        finally:
            db.close()
        assert copies == 0
    finally:
        client.delete(f"/api/v1/knowledge-bases/{kb_id}", headers=auth_headers)
        client.delete(f"/api/v1/users/{created.json()['id']}", headers=auth_headers)


def test_duplicate_refuses_disabled_model(client, auth_headers, model, make_agent):
    """模型已停用时与新建同一口径：400「模型已停用」，不落库。"""
    src = make_agent()
    assert client.post(f"/api/v1/models/{model['id']}/toggle", headers=auth_headers).status_code == 200
    try:
        r = _duplicate(client, auth_headers, src["id"])
        assert r.status_code == 400 and r.json()["detail"] == "模型已停用"
        db = SessionLocal()
        try:
            copies = db.query(Agent).filter(Agent.name == src["name"] + " 副本").count()
        finally:
            db.close()
        assert copies == 0
    finally:
        client.post(f"/api/v1/models/{model['id']}/toggle", headers=auth_headers)


def test_duplicate_writes_audit_with_source(client, auth_headers, make_agent):
    """审计 action=create、resource=agent、resource_id=副本 id，detail 记 duplicated_from。"""
    src = make_agent()
    r = _duplicate(client, auth_headers, src["id"])
    assert r.status_code == 200, r.text
    copy_id = r.json()["id"]
    db = SessionLocal()
    try:
        logs = db.query(AuditLog).filter(AuditLog.resource == "agent", AuditLog.resource_id == copy_id, AuditLog.action == "create").all()
    finally:
        db.close()
    assert len(logs) == 1
    assert logs[0].detail.get("duplicated_from") == src["id"]
    assert logs[0].detail.get("name") == r.json()["name"]
