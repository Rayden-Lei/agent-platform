"""降级可见：向量后端模式、登录限流状态、切片 meta 里的向量后端快照。"""
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete

from app.config import settings
from app.db.models import Document, DocumentChunk, EmbeddingModel
from app.db.session import SessionLocal
from app.rag import embeddings, pipeline


def test_health_reports_embedding_mode(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["embedding_mode"] in ("model", "hash")


def test_system_status_reports_all_dependencies(client, auth_headers):
    r = client.get("/api/v1/system/status", headers=auth_headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["database"]["ok"] is True
    assert set(body["embedding"]) == {"mode", "model", "dim", "configured", "reason", "last_error"}
    assert body["embedding"]["mode"] in ("model", "hash")
    assert isinstance(body["login_guard"]["enabled"], bool)
    assert isinstance(body["scheduler"]["registered_jobs"], int)
    assert isinstance(body["degraded"], list)


def test_hash_fallback_shows_up_as_degraded(client, auth_headers):
    """当前环境用 hash 兜底时，degraded 必须点名 embedding，否则降级就是不可见的。"""
    body = client.get("/api/v1/system/status", headers=auth_headers).json()
    items = [d["item"] for d in body["degraded"]]
    if body["embedding"]["mode"] == "hash":
        assert "embedding" in items
        assert body["embedding"]["reason"]
    else:
        assert "embedding" not in items


def test_caller_cannot_read_system_status(client, auth_headers):
    u = client.post("/api/v1/users", headers=auth_headers, json={
        "username": "pytest-status-caller", "password": "pytest-Passw0rd", "role": "caller",
    })
    assert u.status_code == 200, u.text
    try:
        token = client.post("/api/v1/auth/login", json={
            "username": "pytest-status-caller", "password": "pytest-Passw0rd",
        }).json()["token"]
        r = client.get("/api/v1/system/status", headers={"Authorization": "Bearer " + token})
        assert r.status_code == 403, r.text
    finally:
        client.delete(f"/api/v1/users/{u.json()['id']}", headers=auth_headers)


def test_system_status_version_comes_from_settings(client, auth_headers, monkeypatch):
    """版本号取自 APP_VERSION；未配置时返回 null（页面显示"未设置"，不编版本号）。"""
    monkeypatch.setattr(settings, "APP_VERSION", "v9.9.9")
    body = client.get("/api/v1/system/status", headers=auth_headers).json()
    assert body["version"] == "v9.9.9"

    monkeypatch.setattr(settings, "APP_VERSION", "")
    body = client.get("/api/v1/system/status", headers=auth_headers).json()
    assert body["version"] is None


def test_system_status_started_at_is_fixed_aware_time(client, auth_headers):
    """started_at 是进程启动时刻（不是请求时间）：带时区偏移，且两次请求完全相同。"""
    first = client.get("/api/v1/system/status", headers=auth_headers).json()["started_at"]
    second = client.get("/api/v1/system/status", headers=auth_headers).json()["started_at"]
    assert first == second
    parsed = datetime.fromisoformat(first)
    assert parsed.tzinfo is not None
    assert parsed.utcoffset() is not None


class _FakeJob:
    def __init__(self, job_id: str, next_run_time):
        self.id = job_id
        self.next_run_time = next_run_time


class _FakeScheduler:
    """只实现状态接口用到的两个属性：running 与 get_jobs()。"""

    running = True

    def __init__(self, jobs):
        self._jobs = jobs

    def get_jobs(self):
        return self._jobs


def test_scheduler_new_fields_default_when_not_started(client, auth_headers, monkeypatch):
    """调度器未启动（peek 返回 None，如 pytest / 从实例）：三个新字段要有明确默认值，不能抛错。"""
    monkeypatch.setattr("app.core.scheduler.peek_scheduler", lambda: None)
    body = client.get("/api/v1/system/status", headers=auth_headers).json()
    sched = body["scheduler"]
    assert sched["running"] is False
    assert sched["periodic_jobs"] == 0
    assert sched["system_jobs"] == []
    assert sched["manual_jobs"] == 0
    assert sched["is_leader"] is None


def test_scheduler_splits_periodic_system_and_manual_jobs(client, auth_headers, monkeypatch):
    """按 job id 分成三类：数字串 = 用户定时任务、manual- 前缀 = 立即执行、其余 = 系统周期任务。"""
    next_run = datetime(2026, 12, 8, 3, 10, tzinfo=timezone(timedelta(hours=8)))
    jobs = [
        _FakeJob("12", next_run),
        _FakeJob("system:data-retention", next_run),
        _FakeJob("manual-12-1765000000.0", None),
    ]
    monkeypatch.setattr("app.core.scheduler.peek_scheduler", lambda: _FakeScheduler(jobs))
    monkeypatch.setattr("app.core.scheduler.is_leader", lambda: True)

    sched = client.get("/api/v1/system/status", headers=auth_headers).json()["scheduler"]
    assert sched["registered_jobs"] == 3
    assert sched["periodic_jobs"] == 1
    assert sched["manual_jobs"] == 1
    assert sched["system_jobs"] == [{"id": "system:data-retention", "next_run_at": "2026-12-08T03:10:00+08:00"}]
    assert sched["is_leader"] is True


def test_embedding_failure_degrades_and_is_recorded(monkeypatch):
    """配了向量模型但调用失败：降级 hash，并在状态里留下失败原因。"""
    class _Broken:
        def embed_documents(self, texts):
            raise RuntimeError("模拟向量服务不可用")

        def embed_query(self, text):
            raise RuntimeError("模拟向量服务不可用")

    monkeypatch.setattr(embeddings.settings, "EMBEDDING_API_KEY", "test-key")
    # get_embeddings 2026-11-08 起接受 spec（按知识库的向量模型取客户端），桩要能吃下这个参数
    monkeypatch.setattr(embeddings, "get_embeddings", lambda spec=None: _Broken())
    monkeypatch.setattr(embeddings, "_last_failure", None)

    result = embeddings.embed_texts_detailed(["向量服务挂了也要能入库"])
    assert result.mode == "hash"
    assert len(result.vectors) == 1
    assert len(result.vectors[0]) == settings.EMBEDDING_DIM

    status = embeddings.embedding_status()
    assert status["mode"] == "hash"
    assert status["configured"] is True
    assert "模拟向量服务不可用" in status["last_error"]["error"]


def test_embedding_status_without_key_is_configuration_degradation(monkeypatch):
    monkeypatch.setattr(embeddings.settings, "EMBEDDING_API_KEY", "")
    monkeypatch.setattr(embeddings, "_last_failure", None)
    status = embeddings.embedding_status()
    assert status["configured"] is False
    assert status["mode"] == "hash"
    assert status["last_error"] is None


def test_registered_embedding_model_is_not_reported_as_hash_fallback(client, auth_headers, monkeypatch):
    """.env 没配全局向量模型、但页面上登记了启用的向量模型：知识库用的是后者，不能报"正在用 hash 兜底"。"""
    monkeypatch.setattr(embeddings.settings, "EMBEDDING_API_KEY", "")
    monkeypatch.setattr(embeddings, "_last_failure", None)
    with SessionLocal() as db:
        model = EmbeddingModel(name="pytest-status-embedding", provider="openai", api_base="http://127.0.0.1:9/v1",
                               api_key_enc="x", model_name="pytest-embedding", dim=1024, is_enabled=True)
        db.add(model)
        db.commit()
        model_id = model.id
    try:
        body = client.get("/api/v1/system/status", headers=auth_headers).json()
        assert body["embedding"]["mode"] == "model"
        assert body["embedding"]["reason"] is None
        assert "embedding" not in [d["item"] for d in body["degraded"]]

        # 知识库绑定的模型真的调用失败时必须报出来，不能因为 .env 没配就被"未配置"盖住
        monkeypatch.setattr(embeddings, "_last_failure", {"at": "2026-12-25T00:00:00+00:00", "error": "连接被拒绝", "model": "pytest-embedding"})
        body = client.get("/api/v1/system/status", headers=auth_headers).json()
        assert body["embedding"]["mode"] == "hash"
        assert "pytest-embedding" in body["embedding"]["reason"]
        assert "embedding" in [d["item"] for d in body["degraded"]]
    finally:
        with SessionLocal() as db:
            db.execute(delete(EmbeddingModel).where(EmbeddingModel.id == model_id))
            db.commit()


def _make_kb(client, auth_headers, name: str, model_id: int) -> dict:
    """建一个知识库并绑到给定的向量模型（2026-11-08 起建库必须绑模型）。"""
    r = client.post("/api/v1/knowledge-bases", headers=auth_headers, json={
        "name": name, "description": "pytest", "embedding_model_id": model_id,
        "chunk_size": 200, "chunk_overlap": 20,
    })
    assert r.status_code == 200, r.text
    return r.json()


def test_chunk_meta_records_embedding_backend(client, auth_headers, monkeypatch, embedding_model):
    """切片 meta 要记下实际使用的向量后端，换模型或降级后才知道哪些切片需要重建。"""
    kb = _make_kb(client, auth_headers, "pytest-kb-embedding-meta", embedding_model["id"])
    db = SessionLocal()
    try:
        doc = Document(kb_id=kb["id"], name="pytest-meta.txt", file_path="pytest/unused.txt", file_type="txt", status="uploading")
        db.add(doc)
        db.commit()
        db.refresh(doc)

        # 不接 MinIO：只验证向量后端信息有没有写进 meta
        monkeypatch.setattr(pipeline, "download_file", lambda *a, **k: None)
        monkeypatch.setattr(pipeline, "parse_document", lambda *a, **k: [
            {"content": "智枢平台会把向量后端写进切片 meta。", "meta": {"type": "text"}},
        ])
        pipeline.process_document(doc.id)

        db.expire_all()
        assert db.get(Document, doc.id).status == "ready", db.get(Document, doc.id).error
        chunk = db.query(DocumentChunk).filter(DocumentChunk.doc_id == doc.id).first()
        assert chunk is not None
        assert chunk.meta["embedding_mode"] in ("model", "hash")
        assert chunk.meta["embedding_model"]
        assert chunk.meta["embedding_dim"] == settings.EMBEDDING_DIM
    finally:
        db.close()
        client.delete(f"/api/v1/knowledge-bases/{kb['id']}", headers=auth_headers)


def test_document_processing_failure_is_recorded(client, auth_headers, monkeypatch, embedding_model):
    """解析失败要落到 doc.error，而不是让后台任务静默炸掉、文档永远停在 parsing。"""
    kb = _make_kb(client, auth_headers, "pytest-kb-parse-failure", embedding_model["id"])
    db = SessionLocal()
    try:
        doc = Document(kb_id=kb["id"], name="pytest-bad.txt", file_path="pytest/unused.txt", file_type="txt", status="uploading")
        db.add(doc)
        db.commit()
        db.refresh(doc)

        monkeypatch.setattr(pipeline, "download_file", lambda *a, **k: None)

        def _explode(*_a, **_k):
            raise RuntimeError("模拟解析失败")

        monkeypatch.setattr(pipeline, "parse_document", _explode)
        pipeline.process_document(doc.id)

        db.expire_all()
        failed = db.get(Document, doc.id)
        assert failed.status == "failed"
        assert "模拟解析失败" in failed.error
    finally:
        db.close()
        client.delete(f"/api/v1/knowledge-bases/{kb['id']}", headers=auth_headers)


def test_process_document_on_missing_doc_is_noop():
    pipeline.process_document(99999999)  # 不存在的文档不应抛异常
