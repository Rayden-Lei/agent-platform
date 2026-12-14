"""MinerU PDF 解析（app/rag/mineru_client.py）的纯逻辑测试。

网络调用（申请上传链接、轮询、下载）不在这里测；测的是最容易出错又不需要网络的部分：
content_list 转按页片段、缓存命中/失效、重试策略与缓存清理。
"""
from __future__ import annotations

import os
import time

import pytest

from app.rag import mineru_client
from app.rag.mineru_client import content_list_to_segments


# --------------------------------------------------------------------------- content_list

def test_groups_blocks_by_page_and_page_starts_at_one():
    """同一页的多块按顺序合并；page_idx 0 起，输出 meta.page 从 1 起。"""
    blocks = [
        {"type": "text", "text": "第一页标题", "page_idx": 0},
        {"type": "text", "text": "第一页正文", "page_idx": 0},
        {"type": "text", "text": "第二页正文", "page_idx": 1},
    ]
    segments = content_list_to_segments(blocks)
    assert [s["meta"] for s in segments] == [
        {"type": "pdf", "page": 1},
        {"type": "pdf", "page": 2},
    ]
    assert segments[0]["content"] == "第一页标题\n第一页正文"


def test_skips_blank_pages_and_blocks_without_text():
    """空白页与纯图片块不产生片段 —— 空切片会污染检索结果。"""
    blocks = [
        {"type": "text", "text": "有内容", "page_idx": 0},
        {"type": "text", "text": "   ", "page_idx": 1},
        {"type": "image", "img_path": "images/a.jpg", "page_idx": 1},
    ]
    segments = content_list_to_segments(blocks)
    assert len(segments) == 1
    assert segments[0]["meta"]["page"] == 1


def test_empty_document_returns_placeholder():
    """整份没有文字也要返回占位片段：空列表会被上层当成"解析失败"，两者含义不同。"""
    assert content_list_to_segments([]) == [{"content": "", "meta": {"type": "pdf"}}]


def test_table_html_becomes_pipe_text_with_caption():
    """表格还原成 "列1 | 列2" 的纯文本（检索友好），标题保留，标签不写进切片。"""
    blocks = [{
        "type": "table",
        "table_body": (
            "<table><tr><td>姓名</td><td>年龄</td></tr>"
            "<tr><td>张三</td><td>30</td></tr></table>"
        ),
        "table_caption": ["表1 用户"],
        "page_idx": 0,
    }]
    content = content_list_to_segments(blocks)[0]["content"]
    assert "表1 用户" in content
    assert "姓名 | 年龄" in content
    assert "张三 | 30" in content
    assert "<table>" not in content


def test_image_caption_is_kept():
    blocks = [{"type": "image", "img_caption": ["图1 流程图"], "page_idx": 0}]
    assert content_list_to_segments(blocks)[0]["content"] == "图1 流程图"


def test_equation_block_uses_text():
    blocks = [{"type": "equation", "text": "E = mc^2", "page_idx": 0}]
    assert content_list_to_segments(blocks)[0]["content"] == "E = mc^2"


# --------------------------------------------------------------------------- 配置与错误

def test_missing_api_key_raises_before_any_network(tmp_path, monkeypatch):
    """未配置 key 时直接报错，不做本地兜底、也不发请求。"""
    monkeypatch.setattr(mineru_client.settings, "MINERU_API_KEY", "")
    path = tmp_path / "a.pdf"
    path.write_bytes(b"%PDF-1.4")
    with pytest.raises(mineru_client.MinerUConfigError) as ei:
        mineru_client.parse_pdf_via_mineru(str(path))
    assert "MINERU_API_KEY" in str(ei.value)


# --------------------------------------------------------------------------- 缓存

def _configure(monkeypatch, tmp_path, **overrides):
    monkeypatch.setattr(mineru_client.settings, "MINERU_API_KEY", "test-key")
    monkeypatch.setattr(mineru_client.settings, "MINERU_CACHE_ENABLED", True)
    monkeypatch.setattr(mineru_client.settings, "MINERU_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(mineru_client.settings, "MINERU_CACHE_MAX_AGE_DAYS", 30)
    monkeypatch.setattr(mineru_client.settings, "MINERU_CACHE_MAX_ENTRIES", 1000)
    monkeypatch.setattr(mineru_client.settings, "MINERU_MODEL_VERSION", "vlm")
    monkeypatch.setattr(mineru_client.settings, "MINERU_LANGUAGE", "ch")
    for key, value in overrides.items():
        monkeypatch.setattr(mineru_client.settings, key, value)


def _fake_parse(calls: dict, segments: list | None = None):
    def fake(path: str):
        calls["n"] += 1
        return segments or [{"content": "第一页", "meta": {"type": "pdf", "page": 1}}]
    return fake


def test_cache_hit_skips_second_parse(tmp_path, monkeypatch):
    """同一份 PDF 第二次直接命中缓存，不再调用 MinerU（不消耗额度）。"""
    _configure(monkeypatch, tmp_path)
    calls = {"n": 0}
    monkeypatch.setattr(mineru_client, "_parse_pdf_online", _fake_parse(calls))
    f = tmp_path / "a.pdf"
    f.write_bytes(b"%PDF-1.4 first")

    first = mineru_client.parse_pdf_via_mineru(str(f))
    second = mineru_client.parse_pdf_via_mineru(str(f))
    assert calls["n"] == 1
    assert first == second


def test_cache_miss_after_content_changes(tmp_path, monkeypatch):
    """文件内容不同 → key 不同，必须重新解析。"""
    _configure(monkeypatch, tmp_path)
    calls = {"n": 0}
    monkeypatch.setattr(mineru_client, "_parse_pdf_online", _fake_parse(calls))
    a = tmp_path / "a.pdf"; a.write_bytes(b"%PDF-1.4 A")
    b = tmp_path / "b.pdf"; b.write_bytes(b"%PDF-1.4 B")

    mineru_client.parse_pdf_via_mineru(str(a))
    mineru_client.parse_pdf_via_mineru(str(b))
    assert calls["n"] == 2


def test_cache_key_depends_on_model_version(tmp_path, monkeypatch):
    """换了 MinerU 模型版本，旧缓存不能复用（结果质量/结构可能不同）。"""
    _configure(monkeypatch, tmp_path)
    calls = {"n": 0}
    monkeypatch.setattr(mineru_client, "_parse_pdf_online", _fake_parse(calls))
    f = tmp_path / "a.pdf"; f.write_bytes(b"%PDF-1.4")
    mineru_client.parse_pdf_via_mineru(str(f))
    monkeypatch.setattr(mineru_client.settings, "MINERU_MODEL_VERSION", "pipeline")
    mineru_client.parse_pdf_via_mineru(str(f))
    assert calls["n"] == 2


def test_cache_disabled_always_parses(tmp_path, monkeypatch):
    _configure(monkeypatch, tmp_path, MINERU_CACHE_ENABLED=False)
    calls = {"n": 0}
    monkeypatch.setattr(mineru_client, "_parse_pdf_online", _fake_parse(calls))
    f = tmp_path / "a.pdf"; f.write_bytes(b"%PDF-1.4")
    mineru_client.parse_pdf_via_mineru(str(f))
    mineru_client.parse_pdf_via_mineru(str(f))
    assert calls["n"] == 2


def test_corrupt_cache_treated_as_miss(tmp_path, monkeypatch):
    _configure(monkeypatch, tmp_path)
    calls = {"n": 0}
    monkeypatch.setattr(mineru_client, "_parse_pdf_online", _fake_parse(calls))
    f = tmp_path / "a.pdf"; f.write_bytes(b"%PDF-1.4")
    key = mineru_client._cache_key(str(f))
    path = mineru_client._cache_path(key)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("{ broken json")

    assert mineru_client.parse_pdf_via_mineru(str(f))[0]["content"] == "第一页"
    assert calls["n"] == 1


def test_cleanup_cache_removes_expired_and_keeps_limit(tmp_path, monkeypatch):
    _configure(monkeypatch, tmp_path, MINERU_CACHE_MAX_AGE_DAYS=30, MINERU_CACHE_MAX_ENTRIES=2)
    cache_dir = tmp_path / "cache"
    old_dir = cache_dir / "aa"; old_dir.mkdir(parents=True)
    old = old_dir / "old.json"; old.write_text("{}", encoding="utf-8")
    forty_days_ago = time.time() - 40 * 86400
    os.utime(old, (forty_days_ago, forty_days_ago))

    fresh = []
    for i in range(3):
        p = old_dir / f"fresh{i}.json"
        p.write_text("{}", encoding="utf-8")
        os.utime(p, (time.time() - i * 10, time.time() - i * 10))
        fresh.append(p)

    mineru_client._cleanup_cache()
    assert not old.exists()
    remaining = [p for p in fresh if p.exists()]
    assert len(remaining) == 2


# --------------------------------------------------------------------------- 重试

def test_retry_retries_retryable_then_succeeds(monkeypatch):
    monkeypatch.setattr(mineru_client.settings, "MINERU_MAX_RETRIES", 2)
    monkeypatch.setattr(mineru_client.settings, "MINERU_RETRY_BACKOFF_SECONDS", 0)
    calls = {"n": 0}

    def fn():
        calls["n"] += 1
        if calls["n"] < 3:
            raise mineru_client.MinerURetryableError("网络抖动")
        return "ok"

    assert mineru_client._with_retry(fn, what="测试") == "ok"
    assert calls["n"] == 3


def test_retry_gives_up_after_max_attempts(monkeypatch):
    monkeypatch.setattr(mineru_client.settings, "MINERU_MAX_RETRIES", 1)
    monkeypatch.setattr(mineru_client.settings, "MINERU_RETRY_BACKOFF_SECONDS", 0)
    calls = {"n": 0}

    def fn():
        calls["n"] += 1
        raise mineru_client.MinerURetryableError("一直失败")

    with pytest.raises(mineru_client.MinerURetryableError):
        mineru_client._with_retry(fn, what="测试")
    assert calls["n"] == 2


def test_retry_does_not_retry_non_retryable(monkeypatch):
    """4xx / 配置错误这类确定性失败不重试，避免重复消耗额度。"""
    monkeypatch.setattr(mineru_client.settings, "MINERU_MAX_RETRIES", 3)
    monkeypatch.setattr(mineru_client.settings, "MINERU_RETRY_BACKOFF_SECONDS", 0)
    calls = {"n": 0}

    def fn():
        calls["n"] += 1
        raise mineru_client.MinerUError("文件损坏")

    with pytest.raises(mineru_client.MinerUError):
        mineru_client._with_retry(fn, what="测试")
    assert calls["n"] == 1


def test_request_retries_on_5xx(monkeypatch):
    """HTTP 5xx 必须在重试循环内判定：503 一次后成功，请求次数应为 2。"""
    monkeypatch.setattr(mineru_client.settings, "MINERU_MAX_RETRIES", 1)
    monkeypatch.setattr(mineru_client.settings, "MINERU_RETRY_BACKOFF_SECONDS", 0)
    monkeypatch.setattr(mineru_client, "_assert_public", lambda url: None)

    class Resp:
        def __init__(self, status): self.status_code = status; self.text = "busy"

    responses = [Resp(503), Resp(200)]
    calls = {"n": 0}

    class Client:
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def request(self, *args, **kwargs):
            calls["n"] += 1
            return responses.pop(0)

    monkeypatch.setattr(mineru_client, "_client", lambda timeout: Client())
    resp = mineru_client._request("GET", "https://mineru.net/test", timeout=1)
    assert resp.status_code == 200
    assert calls["n"] == 2
