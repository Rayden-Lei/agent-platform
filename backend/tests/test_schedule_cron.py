"""标准 cron 语义（2026-12-06）：星期编号、日 / 周 OR、时区、预览接口。

修的三件事，每件写错的后果都是静默的：
1. APScheduler 3.x 把星期 0 当周一（标准 cron 的 0 是周日）：`0 9 * * 1-5` 实际在周二到周六跑，
   页面上看不出来，只有到点发现"工作日任务周末跑"才知道。
2. Vixie cron 里"日"和"周"两段都受限是"任一满足即触发"（OR），APScheduler 是 AND：
   `0 9 1 * 1` 本应每月 1 号以及每个周一都跑，实际只在"既是 1 号又是周一"那天跑。
3. 调度器没设时区时退回服务器系统时区：服务器是 UTC，"0 9 * * *" 在北京时间 17 点跑。

断言一律用带 tzinfo 的 now + Asia/Shanghai，不依赖跑测试的机器本地时区。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.config import settings
from app.core.scheduler import build_cron_trigger, is_valid_cron, preview_fire_times

TZ = ZoneInfo("Asia/Shanghai")
# 2026-12-06 是周日：用它做基准，"接下来几次"落在哪一天一目了然
SUNDAY = datetime(2026, 12, 6, 0, 0, tzinfo=TZ)


def _weekdays(runs: list[datetime]) -> list[int]:
    return [r.weekday() for r in runs]


# --------------------------------------------------------------------------- 星期编号

def test_weekday_range_1_to_5_runs_monday_to_friday():
    """`1-5` 是周一到周五（标准 cron），不是周二到周六。"""
    runs = preview_fire_times("0 9 * * 1-5", 5, now=SUNDAY)
    assert _weekdays(runs) == [0, 1, 2, 3, 4], [(r.isoformat(), r.strftime("%A")) for r in runs]
    assert [r.day for r in runs] == [7, 8, 9, 10, 11], "2026-12-06 是周日，首个工作日应是 12-07 周一"


@pytest.mark.parametrize("expr", ["0 9 * * 0", "0 9 * * 7", "0 9 * * sun"])
def test_zero_seven_and_sun_are_all_sunday(expr):
    """0、7、sun 都表示周日 —— 7 与 0 等价是标准 cron 的写法，不能报错也不能当成周日之外的一天。"""
    runs = preview_fire_times(expr, 3, now=SUNDAY.replace(hour=1))
    assert _weekdays(runs) == [6, 6, 6], [(r.isoformat(), r.strftime("%A")) for r in runs]
    assert [r.day for r in runs] == [6, 13, 20]


def test_step_over_weekdays_is_sun_tue_thu_sat():
    """`*/2` 从 0（周日）开始每两天：周日 / 周二 / 周四 / 周六。"""
    runs = preview_fire_times("0 9 * * */2", 5, now=SUNDAY)
    assert _weekdays(runs) == [6, 1, 3, 5, 6], [(r.isoformat(), r.strftime("%A")) for r in runs]


def test_weekday_names_are_case_insensitive():
    """MON-FRI 与 mon-fri 等价：表单里大写很常见，不能因此判非法。"""
    runs = preview_fire_times("0 9 * * MON-FRI", 5, now=SUNDAY)
    assert _weekdays(runs) == [0, 1, 2, 3, 4]


def test_weekday_list_and_mixed_forms():
    """逗号列表、单值、区间混合都要展开成周几集合。"""
    runs = preview_fire_times("0 9 * * mon,wed-fri", 5, now=SUNDAY)
    assert _weekdays(runs) == [0, 2, 3, 4, 0]


def test_weekday_field_converts_to_english_abbreviations():
    """转换结果统一输出英文缩写逗号列表，不再出现数字区间（避免编号歧义再次出现）。"""
    assert "day_of_week='mon,tue,wed,thu,fri'" in str(build_cron_trigger("0 9 * * 1-5"))
    assert "day_of_week='sun,tue,thu,sat'" in str(build_cron_trigger("0 9 * * */2"))
    assert "day_of_week='sun'" in str(build_cron_trigger("0 9 * * 7"))
    # 全部 7 天用 *，不展开成 7 个缩写
    assert "day_of_week" not in str(build_cron_trigger("0 9 * * 0-6"))


# --------------------------------------------------------------------------- 日 / 周关系

def test_day_and_week_both_restricted_use_or_semantics():
    """`0 9 1 * 1` 标准语义 = 每月 1 号 以及 每个周一，不是"既是 1 号又是周一"。"""
    runs = preview_fire_times("0 9 1 * 1", 6, now=SUNDAY)
    days = [r.date().isoformat() for r in runs]
    assert "2026-12-07" in days, f"缺了每周一那次：{days}"
    assert "2027-01-01" in days, f"缺了每月 1 号那次：{days}"
    for r in runs:
        assert r.day == 1 or r.weekday() == 0, f"{r.isoformat()} 既不是 1 号也不是周一"


def test_or_trigger_does_not_duplicate_coinciding_time():
    """2026-06-01 既是 1 号又是周一：两个子触发器同时命中，预览里只能出现一次。

    出现两次不是"多一条记录"这么轻 —— 真调度时同一条 cron 会被触发两次，工作流跑两遍、费用翻倍。
    """
    runs = preview_fire_times("0 9 1 * 1", 10, now=datetime(2026, 5, 25, 0, 0, tzinfo=TZ))
    stamps = [r.isoformat() for r in runs]
    assert len(stamps) == len(set(stamps)), f"有重复触发时间：{stamps}"
    assert stamps.count("2026-06-01T09:00:00+08:00") == 1, stamps


def test_day_star_step_with_week_restriction_is_and():
    """日段以 * 开头（含 */n）时是 AND：只在"奇数日 且 周一"那天触发。"""
    runs = preview_fire_times("0 9 */2 * 1", 5, now=SUNDAY)
    for r in runs:
        assert r.weekday() == 0, f"{r.isoformat()} 不是周一"
        assert r.day % 2 == 1, f"{r.isoformat()} 的日不是奇数（*/2 应把日段限制为奇数）"
    assert [r.date().isoformat() for r in runs] == ["2026-12-07", "2026-12-21", "2027-01-11", "2027-01-25", "2027-02-01"]


# --------------------------------------------------------------------------- 时区

def test_fire_times_use_configured_timezone():
    """按配置时区（默认 Asia/Shanghai）解释：偏移 +8、hour 就是表达式里写的 9。"""
    runs = preview_fire_times("0 9 * * *", 3, now=SUNDAY)
    for r in runs:
        assert r.utcoffset() == timedelta(hours=8), r.isoformat()
        assert r.hour == 9, r.isoformat()
        assert str(r.tzinfo) == settings.SCHEDULE_TIMEZONE


def test_trigger_timezone_is_configured_timezone():
    """触发器本身也带时区，不能靠调度器 / 系统时区兜底。"""
    assert str(build_cron_trigger("0 9 * * *").timezone) == settings.SCHEDULE_TIMEZONE


# --------------------------------------------------------------------------- 非法表达式

@pytest.mark.parametrize("expr, hint", [
    ("0 9 * *", "5 段"),
    ("0 9 * * 8", "周"),
    ("0 9 * * 5-1", "周"),
    ("61 * * * *", "分"),
    ("0 9 ? * *", "日"),
    ("0 9 L * *", "日"),
    ("0 9 * * 1#2", "周"),
])
def test_invalid_expressions_raise_with_readable_message(expr, hint):
    """非法表达式抛 ValueError，消息要能直接给用户看：说清是哪一段错。"""
    with pytest.raises(ValueError) as e:
        build_cron_trigger(expr)
    assert hint in str(e.value), str(e.value)
    assert is_valid_cron(expr) is False


def test_too_long_expression_is_rejected():
    with pytest.raises(ValueError) as e:
        build_cron_trigger("0 " * 60 + "*")
    assert "100" in str(e.value)


def test_valid_expressions_are_accepted():
    for expr in ("* * * * *", "*/5 * * * *", "0 9 1 * *", "30 2 * jan-mar *", "0 9 * * 0-6", "0 9 1 1 *"):
        assert is_valid_cron(expr) is True, expr


# --------------------------------------------------------------------------- 预览接口

def test_preview_endpoint_returns_next_runs(client, auth_headers):
    res = client.post("/api/v1/schedules/preview", headers=auth_headers, json={"cron": "0 9 * * 1-5"})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["valid"] is True and body["error"] is None
    assert body["timezone"] == settings.SCHEDULE_TIMEZONE
    assert len(body["next_runs"]) == 5
    for iso in body["next_runs"]:
        dt = datetime.fromisoformat(iso)
        assert dt.utcoffset() == timedelta(hours=8), iso
        assert dt.weekday() in (0, 1, 2, 3, 4), iso


def test_preview_endpoint_returns_invalid_without_error_status(client, auth_headers):
    """非法表达式返回 200 + valid=false：表单边输入边预览，非法不算请求错误。"""
    res = client.post("/api/v1/schedules/preview", headers=auth_headers, json={"cron": "0 9 * * 8"})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["valid"] is False and body["next_runs"] == []
    assert body["error"] and "周" in body["error"], body
    assert body["timezone"] == settings.SCHEDULE_TIMEZONE


def test_preview_endpoint_rejects_over_100_chars(client, auth_headers):
    res = client.post("/api/v1/schedules/preview", headers=auth_headers, json={"cron": "*" * 101})
    assert res.status_code == 422, res.text


def test_preview_endpoint_rejects_caller(client, caller_headers):
    res = client.post("/api/v1/schedules/preview", headers=caller_headers, json={"cron": "0 9 * * *"})
    assert res.status_code == 403, res.text


def test_preview_endpoint_requires_auth(client):
    assert client.post("/api/v1/schedules/preview", json={"cron": "0 9 * * *"}).status_code in (401, 403)


def test_or_trigger_can_be_registered_on_scheduler():
    """OrTrigger 也要能真的注册进调度器（不能只在预览里算得对）。

    APScheduler 的 jobstore 会对触发器做序列化 / 反序列化，组合触发器若不被支持，
    预览页显示"每月 1 号 + 每周一"正常，实际注册时却抛错 —— 那是最坏的一种：页面说没问题。
    """
    from apscheduler.schedulers.background import BackgroundScheduler

    from app.core import scheduler as scheduler_module
    from app.db.models import ScheduledJob

    sched = BackgroundScheduler()
    sj = ScheduledJob(id=987654322, name="pytest-or-probe", workflow_id=1, user_id=1, cron="0 9 1 * 1", input={})
    scheduler_module._add_job(sched, sj)
    job = sched.get_job(str(sj.id))
    assert job is not None, "OrTrigger 的任务没有注册进调度器"
    assert job.trigger.__class__.__name__ == "OrTrigger"
    # 不启动过的调度器无需 shutdown


def test_create_schedule_with_invalid_cron_is_still_422(client, auth_headers):
    """新建 / 更新定时任务时 cron 非法仍是 422（判据换成新函数，行为不变）。"""
    res = client.post("/api/v1/schedules", headers=auth_headers, json={
        "name": "pytest-cron-bad-" + uuid.uuid4().hex[:6], "workflow_id": 999999999, "cron": "0 9 * * 8", "input": {},
    })
    assert res.status_code == 422, res.text
    assert "cron 表达式非法" in res.json()["detail"][0]["msg"]
