"""连通测试（POST /models/{id}/test）：流式测首字，失败一律回退非流式；每次上游请求恰好一行 llm_calls。

审查实测的三种"不支持流式"形态都必须回退到改动前（HEAD）的非流式路径：
① 对 stream=true 回 200 + application/json（不是 SSE，流式解析拿到 0 个分块）；
② 直接 400（只对 stream=true 拒绝）；
③ 模型类没实现异步流式（astream 一调用就抛 NotImplementedError）。
这三种回退后成败与错误文案与改动前一致，ttft_ms 为 null；回退请求必须显式 stream=false，
否则上游会收到两次 stream=true（② 回退必失败）。

llm_calls 口径：一次真实的上游请求恰好一行；回退确实又发了一次请求，所以另记一行。
④ 正常 SSE：1 行；⑤ 401（流式与回退都失败）：2 行。

上游一律用 httpx.MockTransport 打桩，不发网络请求；模型经接口创建（与业务同一条路径）。
"""
from __future__ import annotations

import json
import uuid

import httpx
import pytest

from app.db.models import LlmCall
from app.db.session import SessionLocal
from app.model_gateway import breaker, gateway
from app.model_gateway.reasoning import ReasoningChatOpenAI


# --------------------------------------------------------------------------- 替身上游

_JSON_BODY = {
    "id": "cmpl-pytest", "object": "chat.completion", "created": 0, "model": "m",
    "choices": [{"index": 0, "message": {"role": "assistant", "content": "pong"}, "finish_reason": "stop"}],
    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
}

_SSE_FRAMES = [
    {"id": "1", "object": "chat.completion.chunk", "created": 0, "model": "m",
     "choices": [{"index": 0, "delta": {"content": "po"}, "finish_reason": None}]},
    {"id": "1", "object": "chat.completion.chunk", "created": 0, "model": "m",
     "choices": [{"index": 0, "delta": {"content": "ng"}, "finish_reason": None}]},
    {"id": "1", "object": "chat.completion.chunk", "created": 0, "model": "m",
     "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
]


class _SseStream(httpx.AsyncByteStream):
    """真流：分块产出 SSE 帧（httpx.Response(content=...) 会带缓存，根本不走传输层的流式路径）。"""

    def __init__(self, chunks: list[bytes]):
        self._chunks = chunks

    async def __aiter__(self):
        for chunk in self._chunks:
            yield chunk


def _sse_response() -> httpx.Response:
    body = "".join("data: " + json.dumps(f) + "\n\n" for f in _SSE_FRAMES) + "data: [DONE]\n\n"
    half = len(body) // 2
    return httpx.Response(200, stream=_SseStream([body[:half].encode(), body[half:].encode()]),
                          headers={"content-type": "text/event-stream"})


class ProbeEnv:
    """模型 + llm_calls 统计；上游由各用例按形态打桩。"""

    def __init__(self, client, headers):
        self.client = client
        self.headers = headers
        self.ids: list[int] = []
        self.requests: list[dict] = []

    def create(self) -> dict:
        payload = {
            "name": "pytest-probe-" + uuid.uuid4().hex[:8], "provider": "openai",
            "api_base": "https://pytest-probe.invalid/v1", "api_key": "sk-test",
            "model_name": "pytest-probe-model", "default_params": {},
        }
        res = self.client.post("/api/v1/models", headers=self.headers, json=payload)
        assert res.status_code == 200, res.text
        row = res.json()
        self.ids.append(row["id"])
        return row

    def upstream(self, monkeypatch, mode: str) -> list[dict]:
        """mode：json / 400 / 401 / sse。返回按顺序记录的请求体（断言 stream 开关）。

        400 只针对 stream=true：模拟"不支持流式参数"的上游，非流式请求是通的（这正是回退的意义）。
        """
        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content) if request.content else {}
            self.requests.append(body)
            if mode == "json":
                return httpx.Response(200, json=_JSON_BODY)
            if mode == "400":
                if body.get("stream"):
                    return httpx.Response(400, json={"error": {"message": "stream not supported"}})
                return httpx.Response(200, json=_JSON_BODY)
            if mode == "401":
                return httpx.Response(401, json={"error": {"message": "invalid api key"}})
            if mode == "conn":
                raise httpx.ConnectError("connection refused", request=request)
            return _sse_response() if body.get("stream") else httpx.Response(200, json=_JSON_BODY)

        monkeypatch.setattr(gateway, "async_client",
                            lambda url, timeout: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
        monkeypatch.setattr(gateway, "sync_client",
                            lambda url, timeout: httpx.Client(transport=httpx.MockTransport(handler)))
        return self.requests

    def calls(self) -> list[LlmCall]:
        db = SessionLocal()
        try:
            rows = db.query(LlmCall).filter(LlmCall.model_id.in_(self.ids)).order_by(LlmCall.id).all()
            for row in rows:
                db.expunge(row)
            return rows
        finally:
            db.close()


@pytest.fixture
def probe_env(client, auth_headers):
    env = ProbeEnv(client, auth_headers)
    breaker.reset()
    try:
        yield env
    finally:
        for mid in env.ids:
            env.client.delete(f"/api/v1/models/{mid}", headers=auth_headers)
        db = SessionLocal()
        try:
            db.query(LlmCall).filter(LlmCall.model_id.in_(env.ids)).delete(synchronize_session=False)
            db.commit()
        finally:
            db.close()
        breaker.reset()


def _test(client, headers, model_id: int) -> dict:
    res = client.post(f"/api/v1/models/{model_id}/test", headers=headers)
    assert res.status_code == 200, res.text
    return res.json()["data"]


def _statuses(rows) -> list[str]:
    return [row.status for row in rows]


# --------------------------------------------------------------------------- ① 200 + JSON（非 SSE）

def test_stream_attempt_json_falls_back_to_non_streaming(client, auth_headers, probe_env, monkeypatch):
    """部分代理网关对 stream=true 回 200 + JSON：流式解析拿不到分块，必须回退非流式。"""
    probe_env.upstream(monkeypatch, "json")
    m = probe_env.create()
    data = _test(client, auth_headers, m["id"])

    assert data["ok"] is True, data
    assert data["reply"] == "pong"
    assert data["ttft_ms"] is None
    assert isinstance(data["latency_ms"], int) and data["latency_ms"] >= 0
    # 回退必须显式 stream=false；否则上游收到两次 stream=true
    assert [r.get("stream") for r in probe_env.requests] == [True, False]
    rows = probe_env.calls()
    assert len(rows) == 2, [(r.status, r.http_status, r.error) for r in rows]
    assert _statuses(rows) == ["error", "success"]


# --------------------------------------------------------------------------- ② 400

def test_stream_400_falls_back_to_non_streaming(client, auth_headers, probe_env, monkeypatch):
    """上游明确拒绝 stream=true（400）：回退的请求不带流式后应当成功。"""
    probe_env.upstream(monkeypatch, "400")
    m = probe_env.create()
    data = _test(client, auth_headers, m["id"])

    assert data["ok"] is True, data
    assert data["reply"] == "pong"
    assert data["ttft_ms"] is None
    assert [r.get("stream") for r in probe_env.requests] == [True, False]
    rows = probe_env.calls()
    assert len(rows) == 2, [(r.status, r.http_status, r.error) for r in rows]
    assert _statuses(rows) == ["error", "success"]


# --------------------------------------------------------------------------- ③ astream 调用即抛

def test_astream_not_implemented_falls_back(client, auth_headers, probe_env, monkeypatch):
    """模型类没实现异步流式：astream 调用当场抛 NotImplementedError，也要回退非流式。

    这次尝试没有发出 HTTP 请求，所以 llm_calls 只多了回退那一行（不是两次请求）。
    """
    probe_env.upstream(monkeypatch, "json")

    def _no_stream(self, *args, **kwargs):
        raise NotImplementedError("async streaming not implemented")

    monkeypatch.setattr(ReasoningChatOpenAI, "astream", _no_stream)
    m = probe_env.create()
    data = _test(client, auth_headers, m["id"])

    assert data["ok"] is True, data
    assert data["reply"] == "pong"
    assert data["ttft_ms"] is None
    assert [r.get("stream") for r in probe_env.requests] == [False]
    rows = probe_env.calls()
    assert len(rows) == 1, [(r.status, r.http_status, r.error) for r in rows]
    assert rows[0].status == "success"


# --------------------------------------------------------------------------- ④ 正常 SSE

def test_stream_success_has_ttft_and_one_call(client, auth_headers, probe_env, monkeypatch):
    """正常 SSE：一次请求、有首 token 耗时；成功的流式行为不变。"""
    probe_env.upstream(monkeypatch, "sse")
    m = probe_env.create()
    data = _test(client, auth_headers, m["id"])

    assert data["ok"] is True and data["reply"] == "pong"
    assert isinstance(data["ttft_ms"], int) and data["ttft_ms"] >= 0
    assert [r.get("stream") for r in probe_env.requests] == [True]
    rows = probe_env.calls()
    assert len(rows) == 1, [(r.status, r.http_status, r.error) for r in rows]
    assert rows[0].status == "success"


# --------------------------------------------------------------------------- ⑤ 401（两次都失败）

def test_auth_failure_keeps_one_call_per_attempt(client, auth_headers, probe_env, monkeypatch):
    """流式与回退都 401：失败文案取回退那次（与改动前一致），两次请求各一行日志。"""
    probe_env.upstream(monkeypatch, "401")
    m = probe_env.create()
    data = _test(client, auth_headers, m["id"])

    assert data["ok"] is False
    assert "401" in data["error"] and "invalid api key" in data["error"]
    assert data["ttft_ms"] is None
    assert [r.get("stream") for r in probe_env.requests] == [True, False]
    rows = probe_env.calls()
    assert len(rows) == 2, [(r.status, r.http_status, r.error) for r in rows]
    assert _statuses(rows) == ["error", "error"]


# --------------------------------------------------------------------------- ⑥ 连不上（传输层异常）

def test_connection_error_keeps_one_call_per_attempt(client, auth_headers, probe_env, monkeypatch):
    """上游连不上：传输层异常路径与调用方收尾都不能各落一行，否则一次请求记两条。"""
    probe_env.upstream(monkeypatch, "conn")
    m = probe_env.create()
    data = _test(client, auth_headers, m["id"])

    assert data["ok"] is False
    assert data["ttft_ms"] is None
    assert [r.get("stream") for r in probe_env.requests] == [True, False]
    rows = probe_env.calls()
    assert len(rows) == 2, [(r.status, r.http_status, r.error) for r in rows]
    assert _statuses(rows) == ["error", "error"]
