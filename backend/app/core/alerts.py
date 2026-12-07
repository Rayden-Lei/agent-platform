"""写站内告警（docs/15 OP-11）：关键事件自动生成告警，按「规则 + 对象」去重并在静默期内累加。

为什么放在 core 而不是 services
------------------------------
事件源分布在各层：模型熔断在 model_gateway/breaker.py、文档解析失败在 rag/pipeline.py，
定时任务与 API Key 配额在 services 里。按 docs/06 第 1 节的依赖方向，model_gateway / rag 不能调 services，
所以"写告警"放在大家都能依赖的 core（与 core/audit.py 的 record_audit 同一个道理）；
告警的查询、已读与保留期清理仍在 services/alert_service.py。

设计要点
--------
- **旁路**：告警不是业务结果的一部分。所有钩子都走本模块的包装函数，
  写库失败只记 ERROR 日志、绝不向调用方抛异常，也不改变原流程的返回值。
- **独立短会话**：钩子跑在对话热路径上（熔断、Key 扣配额），用 `SessionLocal` 另开会话、
  单条 SQL、立即提交并关闭；不等原事务、不重试。写失败就放弃这一次告警，宁可丢告警也不拖慢请求。
- **一条 SQL 完成去重与静默判定**：`INSERT … ON CONFLICT DO UPDATE` + 同一语句里的 `DELETE`
  （用 CTE 的 RETURNING 结果），不先查后改。`UNIQUE (rule, dedupe_key)` 是唯一权威。
- **静默期内的重复不重复打扰**：只累加 `occurrences`、刷新最后时间与标题 / 正文，已读状态保持不变；
  超过静默期视为一次新事件，删除该告警的全部已读记录，让它重新变成未读。

规则取值固定在 `RULES` 里（含中文名与默认级别），调用方不要传别的值。
"""
from __future__ import annotations

import logging
import math

from sqlalchemy import text

from app.config import settings
from app.core import alert_webhook
from app.db.models import ScheduledJob
from app.db.session import SessionLocal

logger = logging.getLogger(__name__)

# 规则字典：rule → (中文名, 默认级别)。取值固定，新增事件源时在这里加一行。
RULES: dict[str, tuple[str, str]] = {
    "model_breaker_open": ("模型熔断打开", "error"),
    "schedule_fire_failed": ("定时任务触发失败", "error"),
    "schedule_fire_skipped": ("定时任务本次被跳过", "warning"),
    "schedule_fire_missed": ("定时任务错过触发", "warning"),
    "document_parse_failed": ("文档解析失败", "warning"),
    "api_key_quota_80": ("API Key 配额即将用尽", "warning"),
    "api_key_quota_100": ("API Key 配额已用尽", "error"),
    # 每分钟评估一次（scheduler 的 alert_eval 任务）：运行超过 STUCK_RUN_MINUTES 仍未结束
    "run_stuck": ("运行超时未结束", "warning"),
}

# 字段长度与表结构一致：超长时截断，而不是让 INSERT 因 varchar 越界失败
_TITLE_MAX = 200
_KEY_MAX = 128
_LINK_MAX = 255


def _cut(value: str | None, limit: int) -> str | None:
    if value is None:
        return None
    return value[:limit]


def silence_minutes() -> int:
    """静默期（分钟）的当前值；单独暴露给测试与文档用。"""
    return int(settings.ALERT_SILENCE_MINUTES)


def quota_thresholds(quota: int) -> tuple[int, int]:
    """配额的 80% / 100% 两个触发点（80% 向上取整，至少 1）。"""
    return max(1, math.ceil(quota * 0.8)), quota


def raise_alert(rule: str, dedupe_key: str, severity: str, title: str,
                detail: str | None = None, link: str | None = None) -> int | None:
    """写一条告警并返回 id；同规则同对象已存在时按静默期规则合并。

    - 距上次 `last_at` 不超过 `ALERT_SILENCE_MINUTES`：`occurrences + 1`、刷新 `last_at` 与
      `title / detail / severity / link`，**不动已读记录**（静默期内重复不重复打扰）；
    - 超过静默期：同样只更新这一行（`first_at` 不变），并删除它的全部已读记录，使其重新未读；
    - 两条分支都在**同一条 SQL** 里完成：`prev` 取语句快照里的旧 `last_at`，
      `upsert` 做 `ON CONFLICT DO UPDATE`，`reset_reads` 用 `upsert` 的 RETURNING 结果判定是否清已读。

    写库失败只记 ERROR 并返回 None —— 告警是旁路，任何异常都不能抛给调用方。
    """
    if rule not in RULES:
        # 规则取值是代码常量，写错是开发期错误：记 ERROR 记清楚，但绝不向调用方抛
        logger.error("告警规则未登记，丢弃本次告警 rule=%s dedupe_key=%s", rule, dedupe_key)
        return None
    key = _cut(str(dedupe_key), _KEY_MAX)
    alert_id = None
    fresh_snapshot = None
    db = SessionLocal()
    try:
        result = db.execute(text("""
            WITH prev AS (
                SELECT last_at FROM alert_events WHERE rule = :rule AND dedupe_key = :key
            ), upsert AS (
                INSERT INTO alert_events
                    (rule, dedupe_key, severity, title, detail, link, occurrences, first_at, last_at)
                VALUES
                    (:rule, :key, :severity, :title, :detail, :link, 1, now(), now())
                ON CONFLICT (rule, dedupe_key) DO UPDATE SET
                    severity = EXCLUDED.severity,
                    title = EXCLUDED.title,
                    detail = EXCLUDED.detail,
                    link = EXCLUDED.link,
                    -- 静默期内累加次数；超过静默期只刷新内容与时间（first_at 不变）
                    occurrences = CASE
                        WHEN alert_events.last_at >= now() - make_interval(mins => :silence)
                        THEN alert_events.occurrences + 1
                        ELSE alert_events.occurrences
                    END,
                    last_at = now()
                RETURNING id, occurrences
            ), reset_reads AS (
                DELETE FROM alert_reads
                WHERE alert_id IN (SELECT id FROM upsert)
                  AND NOT EXISTS (
                      SELECT 1 FROM prev
                      WHERE prev.last_at >= now() - make_interval(mins => :silence)
                  )
            )
            -- fresh 与 reset_reads 同一口径：新告警，或已超过静默期重新打开（刚被清成未读）。
            -- 群机器人推送只认 fresh，静默期内的重复只累加次数、不再打扰群里。
            SELECT u.id, u.occurrences, NOT EXISTS (
                SELECT 1 FROM prev WHERE prev.last_at >= now() - make_interval(mins => :silence)
            ) AS fresh
            FROM upsert u
        """), {
            "rule": rule, "key": key, "severity": severity,
            "title": _cut(title, _TITLE_MAX), "detail": detail,
            "link": _cut(link, _LINK_MAX), "silence": silence_minutes(),
        })
        row = result.one_or_none()
        db.commit()
        if row is not None:
            alert_id = row[0]
            if row[2]:
                fresh_snapshot = {
                    "id": alert_id, "rule": rule, "severity": severity,
                    "title": _cut(title, _TITLE_MAX), "detail": detail,
                    "link": _cut(link, _LINK_MAX), "occurrences": row[1],
                }
    except Exception:
        db.rollback()
        logger.exception("告警写入失败（不影响原流程）rule=%s dedupe_key=%s", rule, key)
    finally:
        db.close()
    # 会话先关，再提交后台任务：推送是旁路，worker 线程自己开会话；测试里若把线程池换成同步执行，
    # 这里关掉会话才不会与 worker 的查询抢同一条连接。
    if fresh_snapshot is not None:
        try:
            alert_webhook.dispatch(fresh_snapshot)
        except Exception:
            logger.exception("告警推送提交失败（不影响原流程）rule=%s", rule)
    return alert_id


def _notify(rule: str, dedupe_key: str, severity: str, title: str,
            detail: str | None = None, link: str | None = None) -> int | None:
    """钩子的统一入口：兜住 `raise_alert` 的任何异常（含测试替身直接抛错），绝不外溢。"""
    try:
        return raise_alert(rule, dedupe_key, severity, title, detail, link)
    except Exception:
        logger.exception("告警钩子异常，已忽略（不影响原流程）rule=%s dedupe_key=%s", rule, dedupe_key)
        return None


# ---------- 各事件源的包装：拼标题 / 正文 / 跳转路径，钩子那边只加一行调用 ----------

def model_breaker_opened(model_id: int, model_name: str, failures: int, error: str) -> None:
    """模型熔断打开：error，跳模型页并打开该模型。由 breaker 在锁外调用。"""
    _notify(
        "model_breaker_open", str(model_id), RULES["model_breaker_open"][1],
        f"模型「{model_name}」熔断打开",
        f"连续失败 {failures} 次，最近错误：{error}",
        f"/models?open={model_id}",
    )


def schedule_fire(schedule_id: int, status: str, reason: str | None) -> None:
    """定时任务触发没有成功（failed / skipped / missed）：跳定时任务页并打开该任务。

    标题带任务名：列表里多条告警时，只有 id 看不出是哪个任务。查名用一次短会话，
    失败就退回通用标题（告警本身不因为查不到名字而丢失）。
    """
    rule = {"failed": "schedule_fire_failed", "skipped": "schedule_fire_skipped",
            "missed": "schedule_fire_missed"}.get(status)
    if rule is None:
        return
    name = None
    db = SessionLocal()
    try:
        name = db.query(ScheduledJob.name).filter(ScheduledJob.id == schedule_id).scalar()
    except Exception:
        logger.warning("查定时任务名称失败，告警标题退回通用文案 schedule_id=%s", schedule_id, exc_info=True)
    finally:
        db.close()
    suffix = {"failed": "触发失败", "skipped": "本次被跳过", "missed": "错过触发"}[status]
    title = f"定时任务「{name}」{suffix}" if name else RULES[rule][0]
    _notify(rule, str(schedule_id), RULES[rule][1], title, reason, f"/schedules?open={schedule_id}")


def document_parse_failed(doc_id: int, doc_name: str, kb_id: int, error: str | None) -> None:
    """文档解析失败：warning，跳文档详情页（知识库 → 文档）。"""
    _notify(
        "document_parse_failed", str(doc_id), RULES["document_parse_failed"][1],
        f"文档「{doc_name}」解析失败",
        error,
        f"/knowledge-bases/{kb_id}/documents/{doc_id}",
    )


def api_key_quota(key_id: int, key_name: str, percent: int, quota: int, used: int) -> None:
    """API Key 配额到达 80% / 100%：跳 API Key 页并打开该 Key。

    只在本次扣减后 `used` 恰好落在阈值的那个请求上调用（见 api_key_service.authenticate），
    不是每次请求都写库；quota 为空（不限次数）时调用方根本不会走到这里。
    """
    rule = "api_key_quota_100" if percent >= 100 else "api_key_quota_80"
    title = (f"API Key「{key_name}」配额已用尽" if percent >= 100
             else f"API Key「{key_name}」配额已使用 80%")
    _notify(rule, str(key_id), RULES[rule][1], title,
            f"已用 {used} / 配额 {quota}", f"/api-keys?open={key_id}")


def raise_stuck_runs(cutoff) -> int:
    """每分钟评估"运行超时未结束"：把超过 STUCK_RUN_MINUTES 仍 running 的运行各写一条告警。

    为什么是一条 INSERT … SELECT
    ---------------------------
    调度器每分钟跑一次，数据量取决于当前 running 的数量；如果先查再逐条 raise_alert，
    就是 N 次往返、N 个事务，而且每条都要单独判静默期。这里用一条语句完成"筛选 + 去重 + 写入"：
    - NOT EXISTS 与 ON CONFLICT 双保险：已有同规则同 dedupe_key 的运行不再插（同一运行只告警一次）；
    - LIMIT 20 兜住异常场景（调度器停摆后一次补跑）不会把告警表刷爆；
    - 返回的行再逐条 dispatch，那只是提交任务、不是 IO。

    运行后来结束了也**不撤销**告警：告警本身是"当时超时"这一事实，历史列表要能解释。
    """
    minutes = int(settings.STUCK_RUN_MINUTES)
    rows = []
    db = SessionLocal()
    try:
        rows = db.execute(text("""
            INSERT INTO alert_events
                (rule, dedupe_key, severity, title, detail, link, occurrences, first_at, last_at)
            SELECT 'run_stuck', r.id::text, :severity,
                   '运行 #' || r.id || ' 超过 ' || CAST(:minutes AS text) || ' 分钟仍未结束',
                   NULL, '/runs/' || r.id, 1, now(), now()
            FROM runs r
            WHERE r.status = 'running'
              AND (r.started_at < :cutoff OR r.started_at IS NULL)
              AND NOT EXISTS (
                  SELECT 1 FROM alert_events a
                  WHERE a.rule = 'run_stuck' AND a.dedupe_key = r.id::text
              )
            ORDER BY r.started_at NULLS FIRST, r.id
            LIMIT 20
            ON CONFLICT (rule, dedupe_key) DO NOTHING
            RETURNING id, dedupe_key, title, detail, link, severity, occurrences
        """), {"cutoff": cutoff, "minutes": minutes, "severity": RULES["run_stuck"][1]}).all()
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("运行超时评估失败（不影响调度器其它任务）")
        return 0
    finally:
        db.close()

    for row in rows:
        try:
            alert_webhook.dispatch({
                "id": row[0], "rule": "run_stuck", "severity": row[5],
                "title": row[2], "detail": row[3], "link": row[4],
                "occurrences": row[6],
            })
        except Exception:
            # dispatch 自己已兜底；这里再兜一层，保证一条坏数据不影响其余
            logger.exception("运行超时告警推送提交失败 alert_id=%s", row[0])
    return len(rows)
