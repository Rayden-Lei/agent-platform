"""模板改版一键同步、版本作者 / 变更说明与更新审计（docs/15 RS-13）。

覆盖的静默失败：
- 模板升版本后，绑定的智能体仍用旧内容，只能逐个打开重存；
- 版本历史看不出谁改的、为什么改；
- 模板更新不留审计，事后查不到谁把线上人设改坏了；
- 一键同步如果误发布或改了线上版本，对外回答会在用户不知情时变化。

同步只写草稿（system_prompt、prompt_template_version），线上版本与快照保持不变；发布仍由人显式操作。
"""
import uuid

import pytest

from app.api.v1.prompt_templates import PromptTemplateIn
from app.db.models import AgentVersion, AuditLog, PromptTemplate, PromptTemplateVersion, User
from app.db.session import SessionLocal
from app.services import agent_service, prompt_template_service

VARS = [
    {"name": "role", "required": True},
    {"name": "tone", "default": "友好"},
]
CONTENT = "你是{{role}}，语气{{tone}}。"


def _uid() -> str:
    return uuid.uuid4().hex[:8]


def _payload(name: str, content: str = CONTENT, variables: list | None = None, change_note: str | None = None) -> dict:
    body = {"name": name, "description": "", "content": content, "variables": VARS if variables is None else variables}
    if change_note is not None:
        body["change_note"] = change_note
    return body


def _versions(client, headers, template_id: int) -> list[dict]:
    res = client.get(f"/api/v1/prompt-templates/{template_id}/versions", headers=headers, params={"page_size": 100})
    assert res.status_code == 200, res.text
    return res.json()["items"]


def _update(client, headers, template: dict, **changes):
    body = {
        "name": template["name"], "description": template.get("description") or "",
        "content": template["content"], "variables": template["variables"], **changes,
    }
    return client.put(f"/api/v1/prompt-templates/{template['id']}", headers=headers, json=body)


def _audit_rows(resource: str, resource_id: int, action: str) -> list[dict]:
    db = SessionLocal()
    try:
        rows = (db.query(AuditLog).filter(AuditLog.resource == resource, AuditLog.resource_id == resource_id,
                                         AuditLog.action == action).order_by(AuditLog.id).all())
        return [{"id": r.id, "detail": r.detail} for r in rows]
    finally:
        db.close()


def _published_snapshot(agent_id: int, version: int) -> dict:
    db = SessionLocal()
    try:
        av = db.query(AgentVersion).filter(AgentVersion.agent_id == agent_id, AgentVersion.version == version).one()
        return av.snapshot
    finally:
        db.close()


@pytest.fixture
def model_id(client, auth_headers):
    res = client.post("/api/v1/models", headers=auth_headers, json={
        "name": "pytest-sync-model-" + _uid(), "provider": "openai", "api_base": "http://upstream.test/v1",
        "api_key": "sk-test", "model_name": "x", "default_params": {},
    })
    assert res.status_code == 200, res.text
    yield res.json()["id"]
    client.delete(f"/api/v1/models/{res.json()['id']}", headers=auth_headers)


@pytest.fixture
def template(client, auth_headers):
    res = client.post("/api/v1/prompt-templates", headers=auth_headers, json=_payload("pytest-sync-tpl-" + _uid()))
    assert res.status_code == 200, res.text
    yield res.json()
    client.delete(f"/api/v1/prompt-templates/{res.json()['id']}", headers=auth_headers)


@pytest.fixture
def agents_cleanup(client, auth_headers):
    created: list[int] = []
    yield created
    for aid in created:
        client.delete(f"/api/v1/agents/{aid}", headers=auth_headers)


def _bind(client, headers, cleanup, model_id: int, template_id: int, variables: dict | None = None) -> dict:
    res = client.post("/api/v1/agents", headers=headers, json={
        "name": "pytest-sync-agent-" + _uid(), "description": "", "model_id": model_id, "params": {},
        "kb_ids": [], "tool_ids": [], "prompt_template_id": template_id,
        "prompt_variables": {"role": "客服"} if variables is None else variables,
    })
    assert res.status_code == 200, res.text
    cleanup.append(res.json()["id"])
    return res.json()


def _sync(client, headers, template_id: int, ids: list[int]):
    return client.post(f"/api/v1/prompt-templates/{template_id}/sync-agents", headers=headers, json={"ids": ids})


# ---------- 版本作者与变更说明 ----------

def test_new_version_records_trimmed_change_note_and_author(client, auth_headers, template):
    res = _update(client, auth_headers, template, content=CONTENT + "简短一点。", change_note="  补充长度约束  ")
    assert res.status_code == 200, res.text
    assert res.json()["version"] == 2
    v2, v1 = _versions(client, auth_headers, template["id"])
    assert v2["version"] == 2 and v2["change_note"] == "补充长度约束"
    assert v2["created_by"] is not None and v2["created_by_username"] == "admin"
    assert v1["version"] == 1 and v1["change_note"] is None


def test_rename_only_keeps_version_and_ignores_change_note(client, auth_headers, template):
    res = _update(client, auth_headers, template, name=template["name"] + "-renamed", change_note="不该记入")
    assert res.status_code == 200, res.text
    assert res.json()["version"] == 1
    items = _versions(client, auth_headers, template["id"])
    assert [v["version"] for v in items] == [1] and items[0]["change_note"] is None


def test_version_author_username_is_null_after_author_deleted(client, auth_headers, template):
    _update(client, auth_headers, template, content=CONTENT + "改一版。")
    v2 = _versions(client, auth_headers, template["id"])[0]

    username = "pytest-sync-author-" + _uid()
    created = client.post("/api/v1/users", headers=auth_headers, json={"username": username, "password": "author123", "role": "developer"})
    assert created.status_code == 200, created.text
    author_id = created.json()["id"]
    db = SessionLocal()
    try:
        row = db.get(PromptTemplateVersion, v2["id"])
        row.created_by = author_id
        db.commit()
    finally:
        db.close()

    assert client.delete(f"/api/v1/users/{author_id}", headers=auth_headers).status_code == 200
    items = _versions(client, auth_headers, template["id"])
    assert items[0]["created_by"] is None and items[0]["created_by_username"] is None


def test_rollback_note_names_source_version(client, auth_headers, template):
    _update(client, auth_headers, template, content=CONTENT + "第二版。")
    v1 = next(v for v in _versions(client, auth_headers, template["id"]) if v["version"] == 1)
    res = client.post(f"/api/v1/prompt-templates/{template['id']}/rollback/{v1['id']}", headers=auth_headers)
    assert res.status_code == 200, res.text
    assert res.json()["version"] == 3
    assert _versions(client, auth_headers, template["id"])[0]["change_note"] == "回滚到 v1"


def test_change_note_over_500_chars_returns_422(client, auth_headers, template):
    res = _update(client, auth_headers, template, change_note="x" * 501)
    assert res.status_code == 422, res.text


# ---------- 更新审计 ----------

def test_update_audit_records_versions_and_skips_when_nothing_changed(client, auth_headers, template):
    before = len(_audit_rows("prompt_template", template["id"], "update"))
    res = _update(client, auth_headers, template, content=CONTENT + "改内容。", change_note="记录一下")
    assert res.status_code == 200 and res.json()["version"] == 2
    rows = _audit_rows("prompt_template", template["id"], "update")
    assert len(rows) == before + 1
    detail = rows[-1]["detail"]
    assert detail["name"] == template["name"]
    assert detail["from_version"] == 1 and detail["to_version"] == 2 and detail["version_changed"] is True
    assert detail["change_note"] == "记录一下"

    # 什么都没变（内容与变量一致，只换了 change_note）：不升版本、不写审计
    same = _update(client, auth_headers, template, content=CONTENT + "改内容。", change_note="另一条说明")
    assert same.status_code == 200 and same.json()["version"] == 2
    assert len(_audit_rows("prompt_template", template["id"], "update")) == before + 1

    # 只改名：审计有 renamed，version_changed 为 false
    renamed = _update(client, auth_headers, template, content=CONTENT + "改内容。", name=template["name"] + "-new")
    assert renamed.status_code == 200
    detail = _audit_rows("prompt_template", template["id"], "update")[-1]["detail"]
    assert detail["version_changed"] is False
    assert detail["renamed"] == {"before": template["name"], "after": template["name"] + "-new"}


# ---------- 一键同步 ----------

def test_sync_outdated_agent_rerenders_draft_and_keeps_live(client, auth_headers, model_id, template, agents_cleanup):
    agent = _bind(client, auth_headers, agents_cleanup, model_id, template["id"])
    assert client.post(f"/api/v1/agents/{agent['id']}/publish", headers=auth_headers).json()["publish_result"] == "published"
    old_prompt = agent["system_prompt"]

    assert _update(client, auth_headers, template, content="新版：你是{{role}}，语气{{tone}}。").status_code == 200
    before = client.get(f"/api/v1/agents/{agent['id']}", headers=auth_headers).json()
    assert before["prompt_template_outdated"] is True and before["prompt_template_version"] == 1

    res = _sync(client, auth_headers, template["id"], [agent["id"]])
    assert res.status_code == 200, res.text
    assert res.json() == {"succeeded": [agent["id"]], "failed": []}

    after = client.get(f"/api/v1/agents/{agent['id']}", headers=auth_headers).json()
    assert after["prompt_template_version"] == 2 and after["prompt_template_outdated"] is False
    assert after["system_prompt"] == "新版：你是客服，语气友好。"
    # 线上版本与快照不变，仍需显式发布
    assert after["published_version"] == 1 and after["has_unpublished_changes"] is True
    snap = _published_snapshot(agent["id"], 1)
    assert snap["system_prompt"] == old_prompt and snap["prompt_template_version"] == 1

    audits = _audit_rows("agent", agent["id"], "update")
    assert audits[-1]["detail"] == {"synced_template": template["id"], "from_version": 1, "to_version": 2}


def _broken_audit(*args, **kwargs):
    raise RuntimeError("audit down")


def test_update_rolls_back_when_audit_fails(template, monkeypatch):
    """审计写失败时模板改动整体回滚：改动与审计同一次提交（record_audit 自带 commit）。

    此前先 commit 业务再写审计：审计一失败，接口 500，可新版本已经落库、审计却少了这一条。
    """
    monkeypatch.setattr(prompt_template_service, "record_audit", _broken_audit)
    db = SessionLocal()
    try:
        admin = db.query(User).filter(User.username == "admin").one()
        data = PromptTemplateIn(**_payload(template["name"], content=CONTENT + "改一下。"))
        with pytest.raises(RuntimeError):
            prompt_template_service.update_template(db, template["id"], data, admin)
    finally:
        db.rollback()
        db.close()
    check = SessionLocal()
    try:
        row = check.get(PromptTemplate, template["id"])
        assert (row.version, row.content) == (1, CONTENT)
        assert check.query(PromptTemplateVersion).filter(PromptTemplateVersion.template_id == template["id"]).count() == 1
    finally:
        check.close()


def test_sync_rolls_back_agent_draft_when_audit_fails(client, auth_headers, model_id, template, agents_cleanup, monkeypatch):
    """同步时审计写失败：这条进失败清单，智能体草稿保持原样（不能"报失败、其实已经改了"）。"""
    agent = _bind(client, auth_headers, agents_cleanup, model_id, template["id"])
    assert _update(client, auth_headers, template, content="新版：你是{{role}}，语气{{tone}}。").status_code == 200
    monkeypatch.setattr(agent_service, "record_audit", _broken_audit)

    res = _sync(client, auth_headers, template["id"], [agent["id"]])
    assert res.status_code == 200, res.text
    assert res.json() == {"succeeded": [], "failed": [{"id": agent["id"], "detail": "服务器内部错误"}]}
    after = client.get(f"/api/v1/agents/{agent['id']}", headers=auth_headers).json()
    assert after["prompt_template_version"] == 1 and after["system_prompt"] == agent["system_prompt"]


def test_sync_latest_agent_is_idempotent_and_writes_no_audit(client, auth_headers, model_id, template, agents_cleanup):
    agent = _bind(client, auth_headers, agents_cleanup, model_id, template["id"])
    before = client.get(f"/api/v1/agents/{agent['id']}", headers=auth_headers).json()
    audits_before = len(_audit_rows("agent", agent["id"], "update"))

    res = _sync(client, auth_headers, template["id"], [agent["id"]])
    assert res.status_code == 200 and res.json()["succeeded"] == [agent["id"]]
    after = client.get(f"/api/v1/agents/{agent['id']}", headers=auth_headers).json()
    assert after["updated_at"] == before["updated_at"]
    assert after["system_prompt"] == before["system_prompt"]
    assert len(_audit_rows("agent", agent["id"], "update")) == audits_before


def test_sync_reports_unbound_missing_and_unknown_agents(client, auth_headers, model_id, template, agents_cleanup):
    unbound = client.post("/api/v1/agents", headers=auth_headers, json={
        "name": "pytest-sync-unbound-" + _uid(), "description": "", "system_prompt": "手填", "model_id": model_id,
        "params": {}, "kb_ids": [], "tool_ids": [],
    }).json()
    agents_cleanup.append(unbound["id"])
    missing_agent = _bind(client, auth_headers, agents_cleanup, model_id, template["id"])

    # 新版新增必填变量，智能体的 prompt_variables 里没有
    new_vars = VARS + [{"name": "extra", "required": True}]
    assert _update(client, auth_headers, template, content="你是{{role}}，语气{{tone}}，{{extra}}。", variables=new_vars).status_code == 200

    res = _sync(client, auth_headers, template["id"], [unbound["id"], missing_agent["id"], 2_000_000_000])
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["succeeded"] == []
    failed = {item["id"]: item["detail"] for item in body["failed"]}
    assert failed[unbound["id"]] == "未绑定该模板"
    assert failed[missing_agent["id"]] == "缺少必填变量：extra"
    assert failed[2_000_000_000] == "智能体不存在"

    unchanged = client.get(f"/api/v1/agents/{missing_agent['id']}", headers=auth_headers).json()
    assert unchanged["prompt_template_version"] == 1 and unchanged["system_prompt"] == missing_agent["system_prompt"]


def test_sync_is_forbidden_for_caller_and_api_key(client, auth_headers, caller_headers, key_scope, template):
    assert client.post(f"/api/v1/prompt-templates/{template['id']}/sync-agents", headers=caller_headers, json={"ids": [1]}).status_code == 403
    key = client.post("/api/v1/api-keys", headers=auth_headers, json={"name": "pytest-sync-key", "quota": 10, **key_scope}).json()
    try:
        res = client.post(f"/api/v1/prompt-templates/{template['id']}/sync-agents", headers={"Authorization": "Bearer " + key["key"]}, json={"ids": [1]})
        assert res.status_code == 403 and "API Key" in res.json()["detail"]
    finally:
        client.delete(f"/api/v1/api-keys/{key['id']}", headers=auth_headers)


def test_sync_ids_empty_or_over_100_returns_422(client, auth_headers, template):
    assert client.post(f"/api/v1/prompt-templates/{template['id']}/sync-agents", headers=auth_headers, json={"ids": []}).status_code == 422
    assert client.post(f"/api/v1/prompt-templates/{template['id']}/sync-agents", headers=auth_headers, json={"ids": list(range(101))}).status_code == 422
