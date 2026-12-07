"""测试数据回收：会话结束时按 `pytest-` 前缀 + 时间窗整组删掉本次运行产生的行。

为什么需要它
------------
用例自己写 `finally: seeded.drop(db)` 只在控制流走到 finally 时才生效。断言失败会被 pytest
捕获、finally 照常执行，但下面这些情况不会：进程被 kill、解释器崩溃、用例在造完数据后
`pytest.exit`、或 finally 里的清理自己抛错。

残留会实打实污染开发库。2026-11-05 的现场：12 个 `pytest-conv-agent-*`、24 个
`pytest-conv-model-*`、8 个 `pytest-kb-acl-*`，运行记录页的"智能体"下拉 14 项里 12 项是垃圾。

边界（对应 ~/.dsh/rules/testing.md 第五节"造数与清理"）
-------------------------------------------------------
- 限定标记：只删名字以 `pytest-` 开头的行；
- 时间窗：只删本次会话开始之后创建的；
- 表白名单：_DELETE_ORDER 里列出的表，别的一律不碰；
- 行数上限：超过 ROW_LIMIT 停下并报错，不放大误删。

真实业务数据（客服、聊天助手、minimax 等）名字不带这个前缀，碰不到。
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

TEST_PREFIX = "pytest-"

# 顺序：子表在前、父表在后。agents.model_id / 各表 created_by 都是 RESTRICT，
# 先删 agents 才能删 models / workflows / users；其余依赖（messages、document_chunks、
# agent_versions、agent_shares、run_nodes）走 ON DELETE CASCADE 自动带走。
_DELETE_ORDER: list[tuple[str, str]] = [
    ("conversations", "title"),      # 级联 messages；runs.conversation_id 置空
    ("agents", "name"),              # 级联 agent_versions / agent_shares / conversations / runs
    ("workflows", "name"),
    ("models", "name"),
    ("knowledge_bases", "name"),     # 级联 documents → document_chunks
    # 必须在 knowledge_bases 之后：knowledge_bases.embedding_model_id 是 RESTRICT 到它，
    # 库还在就删不掉模型（逐行删会跳过并计入 _skipped）。2026-11-08 加这张表时漏了这里，
    # 一轮测试漏出 34 个 pytest-embed-* 模型，全都出现在建库下拉里。
    ("embedding_models", "name"),
    ("prompt_templates", "name"),
    ("scheduled_jobs", "name"),
    ("tools", "name"),              # mcp_server_id 没有外键，先于 mcp_servers 删即可
    ("skills", "name"),
    ("mcp_servers", "name"),
    ("api_keys", "name"),
    ("alert_webhooks", "name"),     # 群机器人配置（docs/15 OP-11）：名称带 pytest- 前缀，created_by 为 SET NULL
    ("users", "username"),           # 最后：上面这些都 RESTRICT 到它
]

ROW_LIMIT = 2000


class CleanupAborted(RuntimeError):
    """待删行数超过上限：说明前缀命中面比预期大，停下来让人确认，不硬删。"""


def _where(column: str) -> str:
    return f'"{column}" like :prefix and created_at >= :since'


def purge_test_rows(db: Session, since: datetime) -> dict[str, int]:
    """删掉 since 之后创建、且名字以 pytest- 开头的行，返回每张表删掉的行数。

    调用方负责 commit。行数超过 ROW_LIMIT 时抛 CleanupAborted，此时一行都没删。

    **逐行删、每行一个 savepoint**。整表一条 DELETE 时，只要有一个 id 还被非测试数据引用
    （如某条真实智能体挂在一个 pytest- 模型上），PostgreSQL 会整体回滚，同表其它本可以删的
    行也一起留下。2026-11-05 实测：models 表里 2 个待删行，其中 1 个被引用，整表跳过导致
    另 1 个也残留。逐行删才能"能删的删掉、删不掉的留下"。
    """
    params = {"prefix": TEST_PREFIX + "%", "since": since}

    planned: dict[str, int] = {}
    for table, column in _DELETE_ORDER:
        sql = text(f'select count(*) from "{table}" where ' + _where(column))
        planned[table] = int(db.execute(sql, params).scalar_one())

    total = sum(planned.values())
    if total > ROW_LIMIT:
        raise CleanupAborted(
            f"待删 {total} 行超过上限 {ROW_LIMIT}：{planned}。"
            "确认前缀命中面无误后再手工处理，不自动放大删除。"
        )

    deleted: dict[str, int] = {}
    skipped = 0
    for table, column in _DELETE_ORDER:
        if not planned[table]:
            continue
        id_sql = text(f'select id from "{table}" where ' + _where(column))
        ids = [row[0] for row in db.execute(id_sql, params)]
        removed = 0
        for row_id in ids:
            savepoint = db.begin_nested()
            try:
                result = db.execute(text(f'delete from "{table}" where id = :id'), {"id": row_id})
                removed += result.rowcount
            except IntegrityError:
                # 还被非测试数据引用：保留，否则会打断真实数据的外键
                savepoint.rollback()
                skipped += 1
                continue
            savepoint.commit()
        if removed:
            deleted[table] = removed

    # MCP 孤儿工具（服务器已删、工具还在）单独扫一遍：它们的 name 不一定以 pytest- 开头，
    # 上面的按名回收够不到（2026-11-07 漏出 10 个）
    orphans = purge_mcp_orphans(db, since)
    if orphans:
        deleted["tools_mcp_orphans"] = orphans

    # 模型调用日志：这张表没有"名字"列（它是日志，不是业务对象），
    # _DELETE_ORDER 那套按名前缀匹配对它不适用。改按 model_name 前缀 + 时间窗回收。
    # 2026-11-08 加这张表时漏了这一步：开发库一轮测试后 319 条调用日志里
    # 大半是 pytest-share-model-* 这类桩模型的记录，真正的线上调用被淹在里面。
    calls = purge_llm_calls(db, since)
    if calls:
        deleted["llm_calls"] = calls

    # 告警（docs/15 OP-11）同样没有"名字"列，但标题里带着对象名（「pytest-…」）：按它 + 时间窗回收。
    # 不清的话熔断 / 定时任务 / 文档解析 / 配额相关的用例每跑一轮都会在开发库留下一串告警，铃铛里全是测试数据
    alerts = purge_alert_events(db, since)
    if alerts:
        deleted["alert_events"] = alerts

    # 工作流 checkpoint（2026-11-15 换成 Postgres checkpointer 之后）：引擎直接跑图的用例
    # （test_workflow_engine / test_workflow_parallel / test_outbound_security）用 engine-test-*、
    # par-test-* 这类 thread_id，它们不对应任何运行记录，会永久堆在 checkpoints 表里。
    threads = purge_checkpoint_threads(db)
    if threads:
        deleted["checkpoint_threads"] = threads

    if skipped:
        deleted["_skipped"] = skipped
    return deleted


def purge_mcp_orphans(db: Session, since: datetime) -> int:
    """兜底回收"服务器已删、工具还在"的测试残留。

    tools.name 由 `{server}_{remote}` 拼成，清洗规则一变就可能不再以 pytest- 开头
    （2026-11-07：连字符被换成下划线，`pytest-mcp-x` 变成 `pytest_mcp_x`，前缀匹配全失效，
    漏出 10 个孤儿工具）。这里不看 name，改看"它指向的服务器已经不存在或名字是 pytest-"。

    删除时顺带把 tool_id 从所有智能体的 tool_ids 里摘掉（JSONB 无外键，删了会留悬空 id）。
    """
    from sqlalchemy import text as _text

    rows = db.execute(_text(
        "select t.id from tools t left join mcp_servers s on s.id = t.mcp_server_id "
        "where t.mcp_server_id is not null and t.created_at >= :since "
        "and (s.id is null or s.name like :prefix)"
    ), {"since": since, "prefix": TEST_PREFIX + "%"}).all()
    ids = [r[0] for r in rows]
    if not ids:
        return 0
    removed = 0
    for tool_id in ids:
        savepoint = db.begin_nested()
        try:
            for (agent_id, tool_ids) in db.execute(_text("select id, tool_ids from agents where tool_ids @> :ids"), {"ids": json.dumps([tool_id])}).all():
                kept = [x for x in (tool_ids or []) if x != tool_id]
                db.execute(_text("update agents set tool_ids = cast(:ids as jsonb) where id = :id"),
                           {"ids": json.dumps(kept), "id": agent_id})
            result = db.execute(_text('delete from tools where id = :id'), {"id": tool_id})
            removed += result.rowcount
        except IntegrityError:
            savepoint.rollback()
            continue
        savepoint.commit()
    return removed


def purge_checkpoint_threads(db: Session) -> int:
    """回收"运行记录已不存在"的 checkpoint thread，返回删掉的 thread 数。

    判据不是名字前缀或时间窗：checkpoint 表没有 name / created_at 列，而且真正决定它该不该留的是
    "还对应得上一份运行记录吗"—— 工作流在线程里跑的时候 runs 行一定已存在（create_run 在 execute 之前），
    所以 runs 里查不到的 thread 只可能是：用例直接编译图跑（thread_id 是 engine-test-* 这类）、
    运行记录被清理掉了（按前缀回收 / 工作流被删级联）。两类都该删。

    不按时间窗限制：这些行如果不删就是永久泄漏，而"runs 里没有"这个判据本身不会命中真实运行。
    """
    from sqlalchemy import text as _text

    rows = db.execute(_text(
        "SELECT DISTINCT thread_id FROM checkpoints "
        "WHERE NOT EXISTS (SELECT 1 FROM runs r WHERE r.id::text = checkpoints.thread_id)"
    )).all()
    threads = [r[0] for r in rows]
    if not threads:
        return 0
    for table in ("checkpoints", "checkpoint_blobs", "checkpoint_writes"):
        db.execute(_text(f"DELETE FROM {table} WHERE thread_id = ANY(:threads)"), {"threads": threads})
    return len(threads)


# 前置回收的宽限期（分钟）：只清这么久以前创建的 pytest- 行。
#
# 为什么不是"清全部历史"（2026-11-18 改）：开发库是共享的，而并行跑测试时（多个 agent / 多个终端
# 同时 pytest）每个会话都会在 sessionstart 执行一次前置回收。原来的判据是"1970 年起全部"，
# 于是**后启动的会话会把先启动的会话正在用的夹具整批删掉** —— 现场表现是一堆看似无关的
# ForeignKeyViolation（agents_model_id_fkey / runs_schedule_id_fkey / run_nodes_run_id_fkey），
# 单独跑每条都通过，合起来跑就红，排查方向被带偏到业务代码上。
#
# 留 30 分钟宽限：被杀进程留下的残留照样会被下一轮清掉（那些行至少是上一次运行留下的），
# 而任何"正在运行中"的会话，其夹具都是刚刚创建的，不会落进这个窗口。
CLEANUP_GRACE_MINUTES = 30


def purge_all_history(grace_minutes: int = CLEANUP_GRACE_MINUTES) -> dict[str, int]:
    """清掉库里**超过宽限期**的 pytest- 前缀历史残留（见 CLEANUP_GRACE_MINUTES）。

    给 pytest_sessionstart 用。为什么需要它：sessionfinish 只在会话正常结束时执行，
    进程被 kill 时完全不跑；即使跑了，它也只覆盖"本次会话开始之后"的行，
    上一轮漏下的永远清不到 —— 于是越积越多，最后出现在知识库/工具/模型列表页上
    （2026-11-15 现场：2 个 pytest-share-kb-*、17 个 pytest-embed-*、110 个 pytest-mcp-bulk-*）。

    安全性：判据仍是 pytest- 前缀（真实业务数据不带），且限定在宽限期之前创建的；
    被非测试数据以 RESTRICT 引用的行会逐个 skip 而不是整批失败；行数超过 ROW_LIMIT 时抛 CleanupAborted。

    残留风险（已知，未在本轮解决）：并行会话**同时结束**时，先结束的那个仍可能删掉
    后结束会话在它开始之后创建的行。彻底解决需要给每个会话一个独立的名称前缀，
    那要改所有用例的造数函数，超出本文件的范围；当前靠"最终交付前串行跑全量"规避。
    """
    from datetime import timedelta, timezone as _tz

    from app.db.session import SessionLocal

    since = datetime.now(_tz.utc) - timedelta(minutes=grace_minutes)
    db = SessionLocal()
    try:
        deleted = purge_test_rows(db, since)
        db.commit()
        return deleted
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def purge_since(since: datetime) -> dict[str, int]:
    """独立开一个会话跑一次回收并提交。给 pytest_sessionfinish 用（那时没有现成的 session）。"""
    from app.db.session import SessionLocal

    db = SessionLocal()
    try:
        deleted = purge_test_rows(db, since)
        db.commit()
        return deleted
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def session_start() -> datetime:
    return datetime.now(timezone.utc)


def purge_llm_calls(db: Session, since: datetime) -> int:
    """回收本次会话产生的模型调用日志。

    判据：model_name 以 pytest- 开头，或 run_id 指向的运行记录已不存在
    （后者覆盖"用真实模型跑测试但运行记录已被删"的情况）。
    时间窗同样限定在本次会话开始之后，不碰真实调用。
    """
    from sqlalchemy import text as _text

    rows = db.execute(_text(
        "select c.id from llm_calls c left join runs r on r.id = c.run_id "
        "where c.started_at >= :since "
        "and (c.model_name like :prefix or (c.run_id is not null and r.id is null))"
    ), {"since": since, "prefix": TEST_PREFIX + "%"}).all()
    ids = [r[0] for r in rows]
    if not ids:
        return 0
    removed = 0
    for call_id in ids:
        savepoint = db.begin_nested()
        try:
            result = db.execute(_text("delete from llm_calls where id = :id"), {"id": call_id})
            removed += result.rowcount
        except IntegrityError:
            savepoint.rollback()
            continue
        savepoint.commit()
    return removed


def purge_alert_events(db: Session, since: datetime) -> int:
    """回收本次会话产生的告警（docs/15 OP-11）。

    判据：标题里带 pytest- 标记，且创建于本次会话开始之后。不要求标记紧跟在「后面：
    文档告警的对象名是文件名，个别用例的文件名带路径（如 /tmp/pytest-legacy-xxx.txt），按开头匹配会漏清。
    告警没有被别的表引用（只有 alert_reads 引用它，ON DELETE CASCADE 一并带走），一条 DELETE 即可。
    """
    result = db.execute(
        text("delete from alert_events where title like :pattern and created_at >= :since"),
        {"pattern": "%" + TEST_PREFIX + "%", "since": since},
    )
    return int(result.rowcount or 0)
