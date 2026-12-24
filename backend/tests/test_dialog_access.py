"""谁能看对话原文（docs/15 D-14 选 B）：管理员看全部；开发者只看自己发起的，和自己创建的智能体收到的。

四个出口同一口径：对话日志、运行记录（列表 / 详情 / 关键词检索 / 导出）、模型调用日志详情、反馈列表。
状态、耗时、用量、报错不算对话内容，所有开发者照常可见；单独运行工作流的输入输出口径不变。
造数直接插库、一次提交，不调模型。
"""
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.db.models import Agent, Conversation, LlmCall, Message, MessageFeedback, ModelConfig, Run, User, Workflow
from app.db.session import SessionLocal

SECRET = "我的手机号是一三八"  # 使用者在对话里说的话，搜不到、看不到才算守住


def _account(client, auth_headers, role: str) -> dict:
    name = f"pytest-dialog-{role}-" + uuid.uuid4().hex[:6]
    created = client.post("/api/v1/users", headers=auth_headers, json={"username": name, "password": "pytest-123", "role": role})
    assert created.status_code == 200, created.text
    token = client.post("/api/v1/auth/login", json={"username": name, "password": "pytest-123"}).json()["token"]
    return {"id": created.json()["id"], "headers": {"Authorization": "Bearer " + token}}


@pytest.fixture
def world(client, auth_headers):
    """开发者 mine 创建了一个智能体，路人 visitor 和它聊过；开发者 other 与这一切无关，但自己也聊过一次。"""
    mine, other, visitor = (_account(client, auth_headers, role) for role in ("developer", "developer", "caller"))
    uid = uuid.uuid4().hex[:6]
    db = SessionLocal()
    model = ModelConfig(name="pytest-dialog-model-" + uid, provider="openai", api_base="http://upstream.test/v1", api_key_enc="x", model_name="x", default_params={})
    db.add(model)
    db.flush()
    agent = Agent(name="pytest-dialog-agent-" + uid, description="", system_prompt="x", model_id=model.id, created_by=mine["id"])
    workflow = Workflow(name="pytest-dialog-wf-" + uid, description="", graph={}, created_by=mine["id"])
    db.add_all([agent, workflow])
    db.flush()

    def _dialog(user_id: int, text: str) -> dict:
        conv = Conversation(user_id=user_id, kind="agent", agent_id=agent.id, title="pytest-dialog-" + text)
        db.add(conv)
        db.flush()
        run = Run(run_type="chat", user_id=user_id, agent_id=agent.id, model_id=model.id, conversation_id=conv.id, source="chat", status="failed",
                  error="上游 502", input={"message": text}, output={"content": "收到：" + text}, started_at=datetime.now(timezone.utc), latency_ms=10)
        db.add(run)
        db.flush()
        answer = Message(conversation_id=conv.id, role="assistant", content="收到：" + text, run_id=run.id)
        call = LlmCall(run_id=run.id, model_id=model.id, model_name="x", purpose="chat", url="http://upstream.test/v1", request_body={"messages": [text]}, response_text=text)
        db.add_all([answer, call])
        db.flush()
        db.add(MessageFeedback(message_id=answer.id, conversation_id=conv.id, rating="dislike", reasons=[], comment=text))
        return {"conversation": conv.id, "run": run.id, "call": call.id}

    visited = _dialog(visitor["id"], SECRET)
    own = _dialog(other["id"], "other 自己问的")
    wf_run = Run(run_type="workflow", user_id=mine["id"], workflow_id=workflow.id, source="ui", status="success", input={"inputs": {"a": "1"}}, output={"b": "2"}, started_at=datetime.now(timezone.utc))
    orphan = LlmCall(run_id=None, model_id=model.id, model_name="x", purpose="summary", request_body={"messages": [SECRET]}, response_text=SECRET)
    probe = LlmCall(run_id=None, model_id=model.id, model_name="x", purpose="probe", request_body={"messages": ["ping"]}, response_text="pong")
    db.add_all([wf_run, orphan, probe])
    db.commit()
    made = {"mine": mine["headers"], "other": other["headers"], "admin": auth_headers, "agent_id": agent.id, "visited": visited, "own": own,
            "workflow_run": wf_run.id, "orphan": orphan.id, "probe": probe.id}
    calls, runs, ids = [visited["call"], own["call"], orphan.id, probe.id], [visited["run"], own["run"], wf_run.id], (agent.id, workflow.id, model.id)
    yield made
    db.rollback()
    db.query(LlmCall).filter(LlmCall.id.in_(calls)).delete()
    db.query(Run).filter(Run.id.in_(runs)).delete()
    db.query(Agent).filter(Agent.id == ids[0]).delete()  # 会话、消息、反馈随外键级联
    db.query(Workflow).filter(Workflow.id == ids[1]).delete()
    db.query(ModelConfig).filter(ModelConfig.id == ids[2]).delete()
    db.query(User).filter(User.id.in_([mine["id"], other["id"], visitor["id"]])).delete()
    db.commit()
    db.close()


def _get(client, headers, path: str, **params):
    r = client.get("/api/v1" + path, headers=headers, params=params)
    assert r.status_code == 200, r.text
    return r.json()


def _window() -> dict:
    now = datetime.now(timezone.utc)
    return {"started_from": (now - timedelta(days=1)).isoformat(), "started_to": (now + timedelta(days=1)).isoformat()}


@pytest.mark.parametrize(("who", "sees_visited"), [("admin", True), ("mine", True), ("other", False)])
def test_conversation_logs_are_scoped(client, world, who, sees_visited):
    ids = {c["id"] for c in _get(client, world[who], "/conversation-logs", kind="agent", target_id=world["agent_id"])["items"]}
    assert (world["visited"]["conversation"] in ids) is sees_visited and world["own"]["conversation"] in ids
    r = client.get(f"/api/v1/conversation-logs/{world['visited']['conversation']}/messages", headers=world[who])
    assert r.status_code == (200 if sees_visited else 404)


@pytest.mark.parametrize(("who", "hidden"), [("admin", False), ("mine", False), ("other", True)])
def test_run_content_is_hidden_but_the_rest_stays(client, world, who, hidden):
    run_id = world["visited"]["run"]
    detail = _get(client, world[who], f"/runs/{run_id}")
    row = next(r for r in _get(client, world[who], "/runs", agent_id=world["agent_id"])["items"] if r["id"] == run_id)
    assert detail["content_hidden"] is hidden and row["content_hidden"] is hidden
    assert (detail["input"], detail["output"], row["output"]) == ((None, None, None) if hidden else ({"message": SECRET}, {"content": "收到：" + SECRET}, {"content": "收到：" + SECRET}))
    assert (detail["status"], detail["error"], detail["latency_ms"]) == ("failed", "上游 502", 10)  # 排查故障要用的照常可见
    overview = _get(client, world[who], "/stats/overview")["recent_runs"]
    assert all(r["output"] is None for r in overview if r["id"] == run_id and hidden)


def test_everyone_sees_what_they_asked_themselves(client, world):
    assert _get(client, world["other"], f"/runs/{world['own']['run']}")["input"] == {"message": "other 自己问的"}
    assert _get(client, world["other"], f"/llm-calls/{world['own']['call']}")["response_text"] == "other 自己问的"


@pytest.mark.parametrize(("who", "found"), [("admin", 1), ("mine", 1), ("other", 0)])
def test_keyword_search_cannot_probe_hidden_content(client, world, who, found):
    """搜得到就等于看得到：看不了原文的人用关键词也搜不出来，列表、汇总、导出三处一致；按报错仍能搜。"""
    params = {"agent_id": world["agent_id"], "q": SECRET, **_window()}
    assert _get(client, world[who], "/runs", **params)["total"] == found
    assert _get(client, world[who], "/runs/summary", **params)["total"] == found
    csv = client.get("/api/v1/runs/export", headers=world[who], params=params).text
    assert len(csv.strip().splitlines()) == 1 + found
    assert _get(client, world[who], "/runs", **{**params, "q": "上游 502"})["total"] == 2


@pytest.mark.parametrize(("who", "hidden"), [("admin", False), ("mine", False), ("other", True)])
def test_llm_call_bodies_follow_the_run(client, world, who, hidden):
    detail = _get(client, world[who], f"/llm-calls/{world['visited']['call']}")
    assert detail["content_hidden"] is hidden and detail["url"] == "http://upstream.test/v1"
    assert (detail["request_body"], detail["response_text"]) == ((None, None) if hidden else ({"messages": [SECRET]}, SECRET))


def test_calls_without_a_run_are_admin_only_except_probes(client, world):
    assert _get(client, world["mine"], f"/llm-calls/{world['orphan']}")["content_hidden"] is True
    assert _get(client, world["admin"], f"/llm-calls/{world['orphan']}")["response_text"] == SECRET
    assert _get(client, world["other"], f"/llm-calls/{world['probe']}")["response_text"] == "pong"


@pytest.mark.parametrize(("who", "hidden"), [("admin", False), ("mine", False), ("other", True)])
def test_feedback_text_is_scoped_but_ratings_are_not(client, world, who, hidden):
    items = _get(client, world[who], f"/agents/{world['agent_id']}/feedbacks")["items"]
    assert len(items) == 2 and {i["rating"] for i in items} == {"dislike"} and all(i["content_hidden"] is hidden for i in items)
    assert (SECRET in [i["comment"] for i in items]) is not hidden and ("收到：" + SECRET in [i["answer_excerpt"] for i in items]) is not hidden


def test_workflow_runs_are_not_dialogs(client, world):
    detail = _get(client, world["other"], f"/runs/{world['workflow_run']}")
    assert detail["content_hidden"] is False and detail["input"] == {"inputs": {"a": "1"}} and detail["output"] == {"b": "2"}
