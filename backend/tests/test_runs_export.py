"""运行记录归因筛选、关键词检索与服务端导出（docs/15 OP-09b）。

为什么单独一个文件：这里的失败大多不会抛异常，只会"悄悄多返回 / 少返回几行"——
- api_key_id 筛选没生效时，页面按 Key 看用量会把别人的运行也算进来；
- q 里的 % / _ 没转义时，搜 "100%" 会捞回所有以 100 开头的记录；
- 导出不带 BOM、不转义公式、把当前页当全量时，用户拿到的是打不开或算错的表格。
导出还必须写审计：导的是可能含对话原文的批量数据，没有留痕就无从追溯。

覆盖：api_key_id 筛选、q 命中 input/output/error、中文命中、% 按字面量、无区间 / 91 天 400、
导出列头与行数、BOM、公式注入转义（含制表符 / 回车开头）、超上限 400、caller 403、导出审计、
stuck / schedule_id / 非默认排序下导出与列表同一批行同一顺序、summary 与列表 total 一致。
"""
from __future__ import annotations

import csv
import io
import re
import uuid
from datetime import datetime, timedelta, timezone

from app.config import settings
from app.db.models import Run, ScheduledJob, User, Workflow
from app.db.session import SessionLocal
from app.services import run_service


def _make_run(db, *, input_data=None, output=None, error=None, api_key_id=None,
              started_at=None, status="success", source=None, latency_ms=0, schedule_id=None) -> Run:
    """直接造运行记录：要精确控制 input / output / error / 发起时间，create_run 只能写 running + 当前时间。"""
    owner = db.query(User).filter(User.username == "admin").first()
    run = Run(
        run_type="workflow", user_id=owner.id, status=status,
        started_at=started_at or datetime.now(timezone.utc),
        input=input_data or {}, output=output or {}, error=error,
        source=source or ("api_key" if api_key_id else "ui"), api_key_id=api_key_id,
        latency_ms=latency_ms, schedule_id=schedule_id,
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    return run


def _drop(db, runs: list[Run]) -> None:
    for run in runs:
        row = db.get(Run, run.id)
        if row is not None:
            db.delete(row)
    db.commit()


def _range(days: int = 1) -> tuple[str, str]:
    """一段包住"一天前发起的运行"的区间（左闭右开，跨度 days 天）。"""
    end = datetime.now(timezone.utc) + timedelta(hours=1)
    return (end - timedelta(days=days)).isoformat(), end.isoformat()


def _key(client, auth_headers, key_scope) -> dict:
    res = client.post("/api/v1/api-keys", headers=auth_headers, json={
        "name": "pytest-runs-export-" + uuid.uuid4().hex[:6],
        "quota": 5,
        "workflow_ids": key_scope["workflow_ids"],
    })
    assert res.status_code == 200, res.text
    return res.json()


def _export(client, auth_headers, params: dict):
    return client.get("/api/v1/runs/export", headers=auth_headers, params=params)


# --------------------------------------------------------------- 1. API Key 归因筛选

def test_list_and_summary_filter_by_api_key(client, auth_headers, key_scope):
    """按 api_key_id 只返回该 Key 发起的运行；summary 用同一条件，顶部统计同步。"""
    key = _key(client, auth_headers, key_scope)
    db = SessionLocal()
    runs: list[Run] = []
    try:
        runs.append(_make_run(db, input_data={"message": "pytest-by-key"}, api_key_id=key["id"]))
        runs.append(_make_run(db, input_data={"message": "pytest-by-ui"}))

        page = client.get("/api/v1/runs", headers=auth_headers,
                          params={"api_key_id": key["id"], "page_size": 100}).json()
        ids = {item["id"] for item in page["items"]}
        assert runs[0].id in ids
        assert runs[1].id not in ids
        assert all(item["api_key_id"] == key["id"] for item in page["items"])

        summary = client.get("/api/v1/runs/summary", headers=auth_headers,
                             params={"api_key_id": key["id"]}).json()
        assert summary["total"] == 1
    finally:
        _drop(db, runs)
        db.close()
        client.delete(f"/api/v1/api-keys/{key['id']}", headers=auth_headers)


# --------------------------------------------------------------- 2. 关键词检索

def test_q_matches_input_output_error_and_chinese(client, auth_headers):
    """q 命中 input / output / error 任一处；中文在 jsonb::text 里是原样字符，直接 ILIKE 可命中。"""
    marker = "pytest-q-" + uuid.uuid4().hex[:6]
    db = SessionLocal()
    runs: list[Run] = []
    try:
        runs.append(_make_run(db, input_data={"message": f"{marker} 中文关键词 在输入"}))
        runs.append(_make_run(db, output={"content": f"{marker} 中文关键词 在输出"}))
        runs.append(_make_run(db, error=f"{marker} 中文关键词 在错误"))

        start, end = _range()
        page = client.get("/api/v1/runs", headers=auth_headers, params={
            "q": f"{marker} 中文关键词", "started_from": start, "started_to": end, "page_size": 100,
        }).json()
        assert {item["id"] for item in page["items"]} == {run.id for run in runs}
        assert page["total"] == 3
    finally:
        _drop(db, runs)
        db.close()


def test_q_treats_percent_as_literal(client, auth_headers):
    """q 里的 % 必须当普通字符：搜 "100%" 不能把 "100分" 也捞回来。"""
    marker = "pytest-pct-" + uuid.uuid4().hex[:6]
    db = SessionLocal()
    runs: list[Run] = []
    try:
        hit = _make_run(db, input_data={"message": f"{marker} 进度 100% 完成"})
        miss = _make_run(db, input_data={"message": f"{marker} 进度 100分 完成"})
        runs = [hit, miss]

        start, end = _range()
        page = client.get("/api/v1/runs", headers=auth_headers, params={
            "q": f"{marker} 进度 100%", "started_from": start, "started_to": end, "page_size": 100,
        }).json()
        ids = {item["id"] for item in page["items"]}
        assert hit.id in ids
        assert miss.id not in ids
    finally:
        _drop(db, runs)
        db.close()


def test_q_requires_range_within_90_days(client, auth_headers):
    """带 q 不带区间 400；跨度超过 90 天 400；正好 90 天允许。"""
    res = client.get("/api/v1/runs", headers=auth_headers, params={"q": "pytest-any"})
    assert res.status_code == 400, res.text
    assert res.json()["detail"] == run_service.SEARCH_RANGE_DETAIL

    start, end = _range(days=91)
    res = client.get("/api/v1/runs", headers=auth_headers,
                     params={"q": "pytest-any", "started_from": start, "started_to": end})
    assert res.status_code == 400, res.text
    assert res.json()["detail"] == run_service.SEARCH_RANGE_DETAIL

    start, end = _range(days=90)
    res = client.get("/api/v1/runs", headers=auth_headers,
                     params={"q": "pytest-any", "started_from": start, "started_to": end})
    assert res.status_code == 200, res.text


# --------------------------------------------------------------- 3. 服务端导出

def test_export_csv_headers_rows_bom_filename_and_audit(client, auth_headers):
    """导出列头、行数、BOM、文件名与审计五样都要对；行数必须等于列表 total。"""
    marker = "pytest-export-" + uuid.uuid4().hex[:6]
    db = SessionLocal()
    runs: list[Run] = []
    try:
        base = datetime.now(timezone.utc) - timedelta(days=1)
        for i in range(3):
            runs.append(_make_run(db, input_data={"message": f"{marker}-{i}"}, started_at=base + timedelta(minutes=i)))
        start, end = _range(days=2)

        res = _export(client, auth_headers, {
            "q": marker, "started_from": start, "started_to": end,
        })
        assert res.status_code == 200, res.text
        assert res.content.startswith(b"\xef\xbb\xbf"), "CSV 必须带 UTF-8 BOM，否则 Excel 打开中文乱码"
        assert res.headers["content-type"].startswith("text/csv; charset=utf-8")
        disposition = res.headers["content-disposition"]
        assert disposition.startswith("attachment;")
        assert re.search(r'runs-\d{8}-\d{6}\.csv', disposition), disposition

        rows = list(csv.reader(io.StringIO(res.content.decode("utf-8-sig"))))
        assert rows[0] == list(run_service.EXPORT_HEADERS)
        assert len(rows) == 4, "表头 + 3 行"

        listing = client.get("/api/v1/runs", headers=auth_headers, params={
            "q": marker, "started_from": start, "started_to": end, "page_size": 1,
        }).json()
        assert listing["total"] == 3

        audits = client.get("/api/v1/audit-logs", headers=auth_headers, params={
            "resource": "run", "action": "export", "page_size": 20,
        }).json()["items"]
        mine = [a for a in audits if (a["detail"].get("filters") or {}).get("q") == marker]
        assert len(mine) == 1, "导出必须留一条审计"
        assert mine[0]["detail"]["rows"] == 3
    finally:
        _drop(db, runs)
        db.close()


def test_export_escapes_formula_injection(client, auth_headers):
    """以 = 开头的单元格前面加单引号，Excel 不会把它当公式执行；逗号 / 引号按 CSV 规则转义。"""
    marker = "pytest-formula-" + uuid.uuid4().hex[:6]
    db = SessionLocal()
    runs: list[Run] = []
    try:
        runs.append(_make_run(db, input_data={"message": marker}, error='=SUM(1,2)'))
        start, end = _range()

        res = _export(client, auth_headers, {
            "q": marker, "started_from": start, "started_to": end,
        })
        assert res.status_code == 200, res.text
        rows = list(csv.reader(io.StringIO(res.content.decode("utf-8-sig"))))
        assert rows[1][-1] == "'=SUM(1,2)"
    finally:
        _drop(db, runs)
        db.close()


def test_export_escapes_tab_and_carriage_return_prefix(client, auth_headers):
    """制表符 / 回车开头也要加单引号：Excel 吞掉开头的制表符后会把后面的 =1+1 当公式执行。

    运行记录导出原先自带一份转义规则，只拦 = + - @，漏了这两种；现在与审计、知识库导出共用 core/csv_export。
    """
    marker = "pytest-tabformula-" + uuid.uuid4().hex[:6]
    db = SessionLocal()
    runs: list[Run] = []
    try:
        runs.append(_make_run(db, input_data={"message": marker}, error="\t=1+1"))
        start, end = _range()
        res = _export(client, auth_headers, {"q": marker, "started_from": start, "started_to": end})
        assert res.status_code == 200, res.text
        rows = list(csv.reader(io.StringIO(res.content.decode("utf-8-sig"))))
        assert rows[1][-1] == "'\t=1+1"
    finally:
        _drop(db, runs)
        db.close()


def _export_ids(client, auth_headers, params: dict) -> list[int]:
    res = _export(client, auth_headers, params)
    assert res.status_code == 200, res.text
    return [int(row[0]) for row in list(csv.reader(io.StringIO(res.content.decode("utf-8-sig"))))[1:]]


def _list_ids(client, auth_headers, params: dict) -> list[int]:
    res = client.get("/api/v1/runs", headers=auth_headers, params={**params, "page_size": 100})
    assert res.status_code == 200, res.text
    return [item["id"] for item in res.json()["items"]]


def test_export_matches_list_for_stuck_filter(client, auth_headers):
    """stuck=true：导出与列表是同一批行 —— 只有超过阈值仍 running 的，刚开始的与已结束的都不算。"""
    marker = "pytest-stuckexp-" + uuid.uuid4().hex[:6]
    stale = datetime.now(timezone.utc) - timedelta(minutes=settings.STUCK_RUN_MINUTES + 5)
    db = SessionLocal()
    runs: list[Run] = []
    try:
        runs = [
            _make_run(db, input_data={"message": f"{marker}-stuck"}, status="running", started_at=stale),
            _make_run(db, input_data={"message": f"{marker}-fresh"}, status="running"),
            _make_run(db, input_data={"message": f"{marker}-done"}, started_at=stale),
        ]
        start, end = _range(days=2)
        params = {"q": marker, "started_from": start, "started_to": end, "stuck": "true"}
        assert _export_ids(client, auth_headers, params) == _list_ids(client, auth_headers, params) == [runs[0].id]
    finally:
        _drop(db, runs)
        db.close()


def test_export_matches_list_for_schedule_filter(client, auth_headers):
    """schedule_id：只导这个定时任务触发的运行，与列表同一批、同一顺序。"""
    db = SessionLocal()
    runs: list[Run] = []
    wf_id = sj_id = None
    try:
        admin = db.query(User).filter(User.username == "admin").first()
        wf = Workflow(name="pytest-runsexp-wf-" + uuid.uuid4().hex[:6], description="", graph={"nodes": [], "edges": []}, created_by=admin.id)
        db.add(wf)
        db.commit()
        wf_id = wf.id
        sj = ScheduledJob(name="pytest-runsexp-" + uuid.uuid4().hex[:6], workflow_id=wf_id, user_id=admin.id, cron="0 9 * * *", input={}, is_enabled=False)
        db.add(sj)
        db.commit()
        sj_id = sj.id
        runs = [_make_run(db, source="schedule", schedule_id=sj_id) for _ in range(2)] + [_make_run(db, source="schedule")]
        params = {"schedule_id": sj_id}
        expected = sorted((r.id for r in runs[:2]), reverse=True)
        assert _export_ids(client, auth_headers, params) == _list_ids(client, auth_headers, params) == expected
    finally:
        _drop(db, runs)
        if sj_id is not None:
            db.delete(db.get(ScheduledJob, sj_id))
        if wf_id is not None:
            db.delete(db.get(Workflow, wf_id))
        db.commit()
        db.close()


def test_export_follows_list_sort(client, auth_headers):
    """非默认排序（耗时升序）：导出的行序与列表一致，不是固定按 id 倒序。"""
    marker = "pytest-sortexp-" + uuid.uuid4().hex[:6]
    db = SessionLocal()
    runs: list[Run] = []
    try:
        runs = [_make_run(db, input_data={"message": f"{marker}-{ms}"}, latency_ms=ms) for ms in (300, 100, 200)]
        start, end = _range()
        params = {"q": marker, "started_from": start, "started_to": end, "sort": "latency_ms", "order": "asc"}
        expected = [runs[1].id, runs[2].id, runs[0].id]
        assert _export_ids(client, auth_headers, params) == _list_ids(client, auth_headers, params) == expected
    finally:
        _drop(db, runs)
        db.close()


def test_export_rejects_over_limit(client, auth_headers, monkeypatch):
    """超过上限 400，detail 带当前行数；上限是模块常量，测试可 monkeypatch。"""
    marker = "pytest-limit-" + uuid.uuid4().hex[:6]
    monkeypatch.setattr(run_service, "EXPORT_MAX_ROWS", 2)
    db = SessionLocal()
    runs: list[Run] = []
    try:
        for i in range(3):
            runs.append(_make_run(db, input_data={"message": f"{marker}-{i}"}))
        start, end = _range()

        res = _export(client, auth_headers, {
            "q": marker, "started_from": start, "started_to": end,
        })
        assert res.status_code == 400, res.text
        assert res.json()["detail"] == "导出超过 2 行（当前 3 行），请缩小筛选范围"
    finally:
        _drop(db, runs)
        db.close()


def test_export_requires_admin_or_developer(client, caller_headers):
    """caller 调导出 403（与 GET /runs 同一个 require_roles）。"""
    res = _export(client, caller_headers, {})
    assert res.status_code == 403, res.text


def test_export_includes_api_key_prefix(client, auth_headers, key_scope):
    """导出接受 api_key_id 筛选，并把 Key 前缀写进"API Key 前缀"列（没有 Key 的运行留空）。"""
    key = _key(client, auth_headers, key_scope)
    db = SessionLocal()
    runs: list[Run] = []
    try:
        runs.append(_make_run(db, input_data={"message": "pytest-key-prefix"}, api_key_id=key["id"]))
        res = _export(client, auth_headers, {"api_key_id": key["id"]})
        assert res.status_code == 200, res.text
        rows = list(csv.reader(io.StringIO(res.content.decode("utf-8-sig"))))
        assert len(rows) == 2
        assert rows[1][8] == key["key_prefix"]
    finally:
        _drop(db, runs)
        db.close()
        client.delete(f"/api/v1/api-keys/{key['id']}", headers=auth_headers)


# --------------------------------------------------------------- 4. summary 随 q 联动

def test_summary_with_q_matches_list_total(client, auth_headers):
    marker = "pytest-summary-" + uuid.uuid4().hex[:6]
    db = SessionLocal()
    runs: list[Run] = []
    try:
        runs = [_make_run(db, input_data={"message": f"{marker}-{i}"}) for i in range(2)]
        start, end = _range()
        params = {"q": marker, "started_from": start, "started_to": end}

        summary = client.get("/api/v1/runs/summary", headers=auth_headers, params=params).json()
        listing = client.get("/api/v1/runs", headers=auth_headers, params={**params, "page_size": 1}).json()
        assert summary["total"] == listing["total"] == 2
    finally:
        _drop(db, runs)
        db.close()
