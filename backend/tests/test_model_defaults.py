"""系统默认模型、能力标签与上下文长度、连通测试耗时、q 匹配模型名（docs/15 RS-02）。

要点：
- 系统默认模型存 system_settings（共享测试库上必须先清再恢复，用例不能把别人的默认值改掉）；
- 摘要在配置了系统任务模型时用它，未配置 / 熔断中退回智能体自己的模型 —— 用替身断言"实际调用的模型"；
- 上游一律打桩，不发网络请求。
"""
import uuid
from dataclasses import dataclass, field

import httpx
import openai
import pytest
from langchain_core.messages import AIMessage, AIMessageChunk

from app.config import settings
from app.db.models import AuditLog, Message, ModelConfig, SystemSetting
from app.db.session import SessionLocal
from app.model_gateway import breaker, gateway
from app.services import chat_service, model_service
from tests.fakes import seed_conversation


@pytest.fixture
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


@dataclass
class DefaultsEnv:
    """共享库上的默认模型测试环境：setup 清空、结束恢复真实值；测试造的模型由它负责删除。"""

    client: object
    headers: dict
    db: object
    ids: list = field(default_factory=list)

    def create(self, name: str | None = None, **extra) -> dict:
        payload = {
            "name": name or "pytest-cap-model-" + uuid.uuid4().hex[:6],
            "provider": "openai",
            "api_base": "https://pytest.invalid/v1",
            "api_key": "sk-test",
            "model_name": extra.pop("model_name", "pytest-model-" + uuid.uuid4().hex[:6]),
            "default_params": {},
            **extra,
        }
        res = self.client.post("/api/v1/models", headers=self.headers, json=payload)
        assert res.status_code == 200, res.text
        row = res.json()
        self.ids.append(row["id"])
        return row

    def clear(self) -> None:
        res = self.client.put("/api/v1/models/defaults", headers=self.headers,
                              json={"default_chat_model_id": None, "system_task_model_id": None})
        assert res.status_code == 200, res.text

    def set_defaults(self, chat: int | None = None, task: int | None = None) -> dict:
        res = self.client.put("/api/v1/models/defaults", headers=self.headers,
                              json={"default_chat_model_id": chat, "system_task_model_id": task})
        assert res.status_code == 200, res.text
        return res.json()


@pytest.fixture
def defaults_env(client, auth_headers, db):
    keys = [model_service.DEFAULT_CHAT_KEY, model_service.SYSTEM_TASK_KEY]
    saved = {s.key: dict(s.value) for s in db.query(SystemSetting).filter(SystemSetting.key.in_(keys)).all()}
    env = DefaultsEnv(client=client, headers=auth_headers, db=db)
    env.clear()
    try:
        yield env
    finally:
        # 先清默认（可能指向用例造的模型），再删模型，最后把真实默认值写回
        env.clear()
        for mid in env.ids:
            env.client.delete(f"/api/v1/models/{mid}", headers=auth_headers)
        db.rollback()
        db.expire_all()
        db.query(SystemSetting).filter(SystemSetting.key.in_(keys)).delete(synchronize_session=False)
        db.expunge_all()
        for key, value in saved.items():
            db.add(SystemSetting(key=key, value=value))
        db.commit()


def _developer(client, auth_headers) -> tuple[int, dict]:
    name = "pytest-dev-" + uuid.uuid4().hex[:6]
    created = client.post("/api/v1/users", headers=auth_headers, json={"username": name, "password": "pytest-Passw0rd", "role": "developer"})
    assert created.status_code == 200, created.text
    token = client.post("/api/v1/auth/login", json={"username": name, "password": "pytest-Passw0rd"}).json()["token"]
    return created.json()["id"], {"Authorization": "Bearer " + token}


def _system_setting_audits(db) -> int:
    return db.query(AuditLog).filter(AuditLog.resource == "system_setting", AuditLog.action == "update").count()


def _conn_error() -> Exception:
    return openai.APIConnectionError(request=httpx.Request("POST", "http://upstream.test/v1/chat/completions"))


# ---------- 默认模型 GET / PUT ----------

def test_defaults_get_shape_and_permissions(client, auth_headers, caller_headers, defaults_env):
    body = client.get("/api/v1/models/defaults", headers=auth_headers).json()
    assert body == {"default_chat_model": None, "system_task_model": None}
    assert client.get("/api/v1/models/defaults", headers=caller_headers).status_code == 403


def test_defaults_put_admin_sets_and_audits(client, auth_headers, db, defaults_env):
    m1 = defaults_env.create()
    m2 = defaults_env.create()
    before = _system_setting_audits(db)

    body = defaults_env.set_defaults(chat=m1["id"], task=m2["id"])
    assert body["default_chat_model"] == {"id": m1["id"], "name": m1["name"]}
    assert body["system_task_model"] == {"id": m2["id"], "name": m2["name"]}
    assert client.get("/api/v1/models/defaults", headers=auth_headers).json() == body

    db.expire_all()
    audits = db.query(AuditLog).filter(AuditLog.resource == "system_setting").order_by(AuditLog.id.desc()).all()
    assert _system_setting_audits(db) == before + 1
    detail = audits[0].detail["defaults"]
    assert detail["default_chat_model_id"] == {"before": None, "after": m1["id"]}
    assert detail["system_task_model_id"] == {"before": None, "after": m2["id"]}

    # 同值重复提交：结果一致、不再写审计
    defaults_env.set_defaults(chat=m1["id"], task=m2["id"])
    db.expire_all()
    assert _system_setting_audits(db) == before + 1

    # 只变一项：审计只记变化的那一项
    defaults_env.set_defaults(chat=m2["id"], task=m2["id"])
    db.expire_all()
    audits = db.query(AuditLog).filter(AuditLog.resource == "system_setting").order_by(AuditLog.id.desc()).all()
    assert _system_setting_audits(db) == before + 2
    assert audits[0].detail["defaults"] == {"default_chat_model_id": {"before": m1["id"], "after": m2["id"]}}


def test_defaults_put_developer_and_caller_forbidden(client, auth_headers, caller_headers, defaults_env):
    m = defaults_env.create()
    dev_id, dev_headers = _developer(client, auth_headers)
    try:
        assert client.get("/api/v1/models/defaults", headers=dev_headers).status_code == 200
        res = client.put("/api/v1/models/defaults", headers=dev_headers,
                         json={"default_chat_model_id": m["id"], "system_task_model_id": None})
        assert res.status_code == 403
        res = client.put("/api/v1/models/defaults", headers=caller_headers,
                         json={"default_chat_model_id": m["id"], "system_task_model_id": None})
        assert res.status_code == 403
    finally:
        client.delete(f"/api/v1/users/{dev_id}", headers=auth_headers)


def test_defaults_put_missing_field_and_bad_model(client, auth_headers, defaults_env):
    m = defaults_env.create()
    res = client.put("/api/v1/models/defaults", headers=auth_headers, json={"default_chat_model_id": m["id"]})
    assert res.status_code == 422

    res = client.put("/api/v1/models/defaults", headers=auth_headers,
                     json={"default_chat_model_id": 99999999, "system_task_model_id": None})
    assert res.status_code == 400 and res.json()["detail"] == "模型不存在或已停用"

    disabled = defaults_env.create()
    assert client.post(f"/api/v1/models/{disabled['id']}/toggle", headers=auth_headers).json()["is_enabled"] is False
    res = client.put("/api/v1/models/defaults", headers=auth_headers,
                     json={"default_chat_model_id": disabled["id"], "system_task_model_id": None})
    assert res.status_code == 400 and res.json()["detail"] == "模型不存在或已停用"


def test_defaults_put_rejects_unknown_field(client, auth_headers, defaults_env):
    """入参只认契约字段：多传字段 422（与其他写接口一致），拼错字段不能被静默忽略。"""
    m = defaults_env.create()
    res = client.put("/api/v1/models/defaults", headers=auth_headers,
                     json={"default_chat_model_id": m["id"], "system_task_model_id": None, "extra": 1})
    assert res.status_code == 422


def test_defaults_null_clears(client, auth_headers, db, defaults_env):
    m = defaults_env.create()
    defaults_env.set_defaults(chat=m["id"], task=m["id"])
    defaults_env.clear()
    assert client.get("/api/v1/models/defaults", headers=auth_headers).json() == {
        "default_chat_model": None, "system_task_model": None,
    }
    db.expire_all()
    assert db.get(SystemSetting, model_service.DEFAULT_CHAT_KEY) is None
    assert db.get(SystemSetting, model_service.SYSTEM_TASK_KEY) is None


def test_defaults_get_hides_disabled_model(client, auth_headers, db, defaults_env):
    m = defaults_env.create()
    defaults_env.set_defaults(chat=m["id"], task=None)
    # 直接改库模拟"绕过校验停用"（正常路径会被 409 挡住，见下一组用例）
    db.query(ModelConfig).filter(ModelConfig.id == m["id"]).update({"is_enabled": False})
    db.commit()
    body = client.get("/api/v1/models/defaults", headers=auth_headers).json()
    assert body["default_chat_model"] is None

    # 存的值指向已删除的模型：同样按 null 返回，不报错
    gone = defaults_env.create()
    defaults_env.set_defaults(chat=None, task=gone["id"])
    db.query(ModelConfig).filter(ModelConfig.id == gone["id"]).delete()
    db.commit()
    body = client.get("/api/v1/models/defaults", headers=auth_headers).json()
    assert body["system_task_model"] is None


@pytest.mark.parametrize("dirty", ["abc", 1.5, True, -3, 0, None, [], {"x": 1}])
def test_defaults_dirty_setting_value_treated_as_unset(client, auth_headers, db, defaults_env, dirty):
    """system_settings 被手工改坏时：默认模型接口与对话热路径都按"未配置"处理，不能 500。"""
    db.query(SystemSetting).filter(SystemSetting.key.in_(
        [model_service.DEFAULT_CHAT_KEY, model_service.SYSTEM_TASK_KEY])).delete(synchronize_session=False)
    db.add(SystemSetting(key=model_service.DEFAULT_CHAT_KEY, value={"model_id": dirty}))
    db.add(SystemSetting(key=model_service.SYSTEM_TASK_KEY, value={"model_id": dirty}))
    db.commit()
    res = client.get("/api/v1/models/defaults", headers=auth_headers)
    assert res.status_code == 200, res.text
    assert res.json() == {"default_chat_model": None, "system_task_model": None}
    assert model_service.system_task_model(db) is None


def test_setting_model_id_accepts_only_positive_integers():
    assert model_service._setting_model_id({"model_id": 7}) == 7
    assert model_service._setting_model_id({"model_id": " 12 "}) == 12
    for bad in ("abc", "1.5", 1.5, True, False, -1, 0, "0", None, [], {}):
        assert model_service._setting_model_id({"model_id": bad}) is None
    assert model_service._setting_model_id("not-a-dict") is None


# ---------- 默认模型被删 / 停用 → 409 ----------

def test_default_model_cannot_be_deleted_or_disabled(client, auth_headers, defaults_env):
    m = defaults_env.create()
    defaults_env.set_defaults(chat=m["id"], task=None)
    res = client.delete(f"/api/v1/models/{m['id']}", headers=auth_headers)
    assert res.status_code == 409 and "默认对话模型" in res.json()["detail"]
    res = client.post(f"/api/v1/models/{m['id']}/toggle", headers=auth_headers)
    assert res.status_code == 409 and "默认对话模型" in res.json()["detail"]

    defaults_env.set_defaults(chat=None, task=m["id"])
    res = client.delete(f"/api/v1/models/{m['id']}", headers=auth_headers)
    assert res.status_code == 409 and "系统任务模型" in res.json()["detail"]


def test_default_model_batch_failures_are_per_item(client, auth_headers, defaults_env):
    m = defaults_env.create()
    defaults_env.set_defaults(chat=m["id"], task=m["id"])
    res = client.post("/api/v1/models/batch", headers=auth_headers, json={"ids": [m["id"]], "action": "disable"})
    assert res.status_code == 200
    failed = res.json()["failed"]
    assert [f["id"] for f in failed] == [m["id"]]
    assert "默认对话模型" in failed[0]["detail"] and "系统任务模型" in failed[0]["detail"]

    res = client.post("/api/v1/models/batch", headers=auth_headers, json={"ids": [m["id"]], "action": "delete"})
    assert [f["id"] for f in res.json()["failed"]] == [m["id"]]
    assert client.get(f"/api/v1/models/{m['id']}", headers=auth_headers).status_code == 200


# ---------- 能力标签与上下文长度 ----------

def test_capabilities_and_context_window_roundtrip(client, auth_headers, defaults_env):
    m = defaults_env.create(capabilities=["vision", "tools", "vision"], context_window=128000)
    assert m["capabilities"] == ["vision", "tools"]  # 去重保序
    assert m["context_window"] == 128000

    payload = {"name": m["name"], "provider": "openai", "api_base": "https://pytest.invalid/v1",
               "model_name": m["model_name"], "default_params": {}, "capabilities": ["reasoning"], "context_window": None}
    res = client.put(f"/api/v1/models/{m['id']}", headers=auth_headers, json=payload)
    assert res.status_code == 200, res.text
    assert res.json()["capabilities"] == ["reasoning"] and res.json()["context_window"] is None


@pytest.mark.parametrize("extra", [
    {"capabilities": ["vision", "unknown"]},
    {"context_window": 0},
    {"context_window": 2_000_001},
])
def test_capabilities_and_context_window_validation(client, auth_headers, extra):
    res = client.post("/api/v1/models", headers=auth_headers, json={
        "name": "pytest-badcap-" + uuid.uuid4().hex[:6], "provider": "openai", "api_base": "https://pytest.invalid/v1",
        "api_key": "sk-test", "model_name": "x", "default_params": {}, **extra,
    })
    assert res.status_code == 422


# ---------- q 同时匹配模型名、通配符按字面量 ----------

def test_q_matches_model_name(client, auth_headers, defaults_env):
    tag = uuid.uuid4().hex[:8]
    m = defaults_env.create(name="pytest-q-name-" + tag, model_name="qmodel-" + tag)
    res = client.get("/api/v1/models", headers=auth_headers, params={"q": "qmodel-" + tag})
    assert m["id"] in [row["id"] for row in res.json()["items"]]


def test_q_percent_is_literal(client, auth_headers, defaults_env):
    tag = uuid.uuid4().hex[:6]
    literal = defaults_env.create(name=f"pytest-pct-100%-{tag}")
    other = defaults_env.create(name=f"pytest-pct-100x-{tag}")
    res = client.get("/api/v1/models", headers=auth_headers, params={"q": f"pytest-pct-100%-{tag}"})
    ids = [row["id"] for row in res.json()["items"]]
    assert literal["id"] in ids and other["id"] not in ids

    # 下划线同样按字面量，不当单字符通配
    literal2 = defaults_env.create(name=f"pytest-{tag}_a_b")
    other2 = defaults_env.create(name=f"pytest-{tag}xa_b")
    res = client.get("/api/v1/models", headers=auth_headers, params={"q": f"{tag}_a_b"})
    ids = [row["id"] for row in res.json()["items"]]
    assert literal2["id"] in ids and other2["id"] not in ids


# ---------- 连通测试：耗时与首 token ----------

class _StreamingFake:
    """流式替身：第一个分块即首 token；记录构造参数便于确认确实走的是被测模型配置。"""

    def __init__(self, **kwargs):
        self.kwargs = kwargs

    async def astream(self, messages):
        yield AIMessageChunk(content="po")
        yield AIMessageChunk(content="ng")

    async def ainvoke(self, messages):
        return AIMessage(content="pong")


def test_connectivity_test_returns_latency_and_ttft(client, auth_headers, defaults_env, monkeypatch):
    monkeypatch.setattr(gateway, "ReasoningChatOpenAI", _StreamingFake)
    m = defaults_env.create()
    res = client.post(f"/api/v1/models/{m['id']}/test", headers=auth_headers)
    assert res.status_code == 200, res.text
    data = res.json()["data"]
    assert data["ok"] is True and data["reply"] == "pong"
    assert isinstance(data["latency_ms"], int) and data["latency_ms"] >= 0
    assert isinstance(data["ttft_ms"], int) and data["ttft_ms"] >= 0


class _NonStreamingFake:
    """不支持流式的替身：没有 astream，退回非流式，ttft 应为 null。"""

    def __init__(self, **kwargs):
        self.kwargs = kwargs

    async def ainvoke(self, messages):
        return AIMessage(content="pong")


def test_connectivity_test_ttft_null_when_no_stream(client, auth_headers, defaults_env, monkeypatch):
    monkeypatch.setattr(gateway, "ReasoningChatOpenAI", _NonStreamingFake)
    m = defaults_env.create()
    data = client.post(f"/api/v1/models/{m['id']}/test", headers=auth_headers).json()["data"]
    assert data["ok"] is True and data["ttft_ms"] is None
    assert isinstance(data["latency_ms"], int)


# ---------- 摘要 / 检索改写用系统任务模型 ----------

class _StubLLM:
    def __init__(self, reply: str):
        self.reply = reply
        self.calls: list = []

    def invoke(self, prompt):
        self.calls.append(prompt)
        return AIMessage(content=self.reply)


def _factory(monkeypatch, llms: dict) -> list:
    """把 chat_service.build_llm 换成按模型 id 取替身的工厂，返回按调用顺序记录的模型 id。"""
    built: list = []

    def fake_build(model, overrides=None):
        built.append(model.id)
        return llms[model.id]

    monkeypatch.setattr(chat_service, "build_llm", fake_build)
    return built


def _seed_messages(db, conv, count: int) -> None:
    for i in range(count):
        db.add(Message(conversation_id=conv.id, role="user" if i % 2 == 0 else "assistant", content=f"消息{i + 1}"))
    db.commit()


@pytest.fixture
def summary_settings(monkeypatch):
    """窗口 6 条、批 3 条：seed 的 10 条消息里更早的 4 条满足"攒够一批"。"""
    monkeypatch.setattr(settings, "CHAT_HISTORY_MAX_MESSAGES", 6)
    monkeypatch.setattr(settings, "CHAT_SUMMARY_BATCH_MESSAGES", 3)


def test_summary_uses_system_task_model(client, auth_headers, db, defaults_env, summary_settings, monkeypatch):
    user_id = client.get("/api/v1/auth/me", headers=auth_headers).json()["id"]
    seeded = seed_conversation(db, user_id, "pytest-task-summary")
    try:
        _seed_messages(db, seeded.conv, 10)
        task = defaults_env.create()
        defaults_env.set_defaults(chat=None, task=task["id"])
        agent_llm = _StubLLM("智能体模型不该做摘要")
        task_llm = _StubLLM("系统任务摘要")
        built = _factory(monkeypatch, {seeded.model_id: agent_llm, task["id"]: task_llm})

        agent_model = db.get(ModelConfig, seeded.model_id)
        assert chat_service.refresh_conversation_summary(db, agent_model, agent_llm, seeded.conv) is True
        assert len(task_llm.calls) == 1 and agent_llm.calls == []
        assert built == [task["id"]]
    finally:
        breaker.reset()
        seeded.drop(db)


def test_summary_falls_back_to_agent_model_without_config(client, auth_headers, db, defaults_env, summary_settings, monkeypatch):
    user_id = client.get("/api/v1/auth/me", headers=auth_headers).json()["id"]
    seeded = seed_conversation(db, user_id, "pytest-task-summary-none")
    try:
        _seed_messages(db, seeded.conv, 10)
        agent_llm = _StubLLM("智能体摘要")
        task_llm = _StubLLM("不该被调用")
        task = defaults_env.create()  # 存在但未设为默认
        built = _factory(monkeypatch, {seeded.model_id: agent_llm, task["id"]: task_llm})
        agent_model = db.get(ModelConfig, seeded.model_id)
        assert chat_service.refresh_conversation_summary(db, agent_model, agent_llm, seeded.conv) is True
        assert len(agent_llm.calls) == 1 and task_llm.calls == []
        assert built == []  # 没配置任务模型：直接用调用方传进来的智能体 llm，不必重建
    finally:
        breaker.reset()
        seeded.drop(db)


def test_summary_falls_back_when_task_model_breaker_open(client, auth_headers, db, defaults_env, summary_settings, monkeypatch):
    user_id = client.get("/api/v1/auth/me", headers=auth_headers).json()["id"]
    seeded = seed_conversation(db, user_id, "pytest-task-summary-breaker")
    try:
        _seed_messages(db, seeded.conv, 10)
        task = defaults_env.create()
        defaults_env.set_defaults(chat=None, task=task["id"])
        monkeypatch.setattr(settings, "MODEL_BREAKER_FAIL_THRESHOLD", 1)
        breaker.reset()
        breaker.record_failure(task["id"], task["name"], _conn_error())
        assert model_service.system_task_model(db) is None

        agent_llm = _StubLLM("智能体摘要")
        task_llm = _StubLLM("熔断中不该被调用")
        _factory(monkeypatch, {seeded.model_id: agent_llm, task["id"]: task_llm})
        agent_model = db.get(ModelConfig, seeded.model_id)
        assert chat_service.refresh_conversation_summary(db, agent_model, agent_llm, seeded.conv) is True
        assert len(agent_llm.calls) == 1 and task_llm.calls == []
    finally:
        breaker.reset()
        seeded.drop(db)


def test_rewrite_uses_system_task_model(client, auth_headers, db, defaults_env, monkeypatch):
    user_id = client.get("/api/v1/auth/me", headers=auth_headers).json()["id"]
    seeded = seed_conversation(db, user_id, "pytest-task-rewrite")
    try:
        monkeypatch.setattr(settings, "RAG_QUERY_REWRITE_ENABLED", True)
        task = defaults_env.create()
        defaults_env.set_defaults(chat=None, task=task["id"])
        agent_llm = _StubLLM("原问题")
        task_llm = _StubLLM("查询一\n查询二\n查询三")
        _factory(monkeypatch, {seeded.model_id: agent_llm, task["id"]: task_llm})

        agent_model = db.get(ModelConfig, seeded.model_id)
        task_model = model_service.system_task_model(db)
        assert task_model is not None and task_model.id == task["id"]
        queries = chat_service._queries_for(agent_model, agent_llm, "原问题", task_model)
        assert queries == ["查询一", "查询二", "查询三"]
        assert len(task_llm.calls) == 1 and agent_llm.calls == []

        # 清除默认后：退回智能体自己的模型
        defaults_env.clear()
        assert model_service.system_task_model(db) is None
        queries = chat_service._queries_for(agent_model, agent_llm, "原问题", None)
        assert queries == ["原问题"]
        assert len(agent_llm.calls) == 1
    finally:
        breaker.reset()
        seeded.drop(db)
