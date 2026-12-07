"""alert_events / alert_reads：站内告警与按用户的已读状态（docs/15 OP-11）。

改什么
------
新增两张表：
- `alert_events`：一条告警一行，按 (rule, dedupe_key) 唯一；记录级别、标题、正文、站内跳转路径、
  累计发生次数与首次 / 最近触发时间。
- `alert_reads`：哪个用户把哪条告警标为已读，主键 (alert_id, user_id)，随告警或用户删除级联清掉。

同时建索引：
- `uq_alert_events_rule_dedupe`：(rule, dedupe_key) 唯一，重复触发靠 INSERT … ON CONFLICT 合并；
- `ix_alert_events_last_at`：(last_at DESC)，列表排序、未读计数与保留期清理（last_at < cutoff）共用。

为什么
------
此前关键事件（模型熔断、定时任务失败 / 跳过 / 错过、文档解析失败、API Key 配额）只能靠翻日志或
页面上的降级横幅发现，管理端没有可回看的通知入口。告警表按「规则 + 对象」去重并带静默期，
避免同一个故障在对话热路径上每次失败都刷一条。

影响
----
- 纯新增表，不改任何现有表与数据。
- 告警本身没有归属人：所有 admin / developer 共用一张列表，已读状态按用户分开记。

执行后必做
---------
重启后端（代码与表要同时到位；模型声明在 app/db/models.py 的 AlertEvent / AlertRead）。

幂等
----
- 建表前查 to_regclass，已存在则跳过；DDL 同时带 IF NOT EXISTS。
- 离线模式（--sql）没有连接，查不了系统表：跳过探测直接输出 DDL，供 review 用。

执行：cd backend && ENV_FILE=.env.local .venv/bin/alembic upgrade head
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision id 必须 ≤32 字符：alembic_version.version_num 是 VARCHAR(32)
revision: str = "20261207_020000_alert_events"
# 串在历史索引补齐迁移之后，保持单 head
down_revision: Union[str, Sequence[str], None] = "20261207_015000_legacy_indexes"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

EVENTS = "alert_events"
READS = "alert_reads"


def _table_exists(bind, table: str) -> bool:
    return bind.execute(sa.text("SELECT to_regclass(current_schema() || '.' || :t)"), {"t": table}).scalar() is not None


def upgrade() -> None:
    if op.get_context().as_sql or not _table_exists(op.get_bind(), EVENTS):
        _create_events()
    op.execute(
        f"CREATE UNIQUE INDEX IF NOT EXISTS uq_{EVENTS}_rule_dedupe ON {EVENTS} (rule, dedupe_key)"
    )
    op.execute(f"CREATE INDEX IF NOT EXISTS ix_{EVENTS}_last_at ON {EVENTS} (last_at DESC)")
    if op.get_context().as_sql or not _table_exists(op.get_bind(), READS):
        _create_reads()


def _create_events() -> None:
    op.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {EVENTS} (
            id BIGSERIAL PRIMARY KEY,
            rule VARCHAR(32) NOT NULL,
            dedupe_key VARCHAR(128) NOT NULL,
            severity VARCHAR(16) NOT NULL,
            title VARCHAR(200) NOT NULL,
            detail TEXT NULL,
            link VARCHAR(255) NULL,
            occurrences INTEGER NOT NULL DEFAULT 1,
            first_at TIMESTAMPTZ NOT NULL,
            last_at TIMESTAMPTZ NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT uq_{EVENTS}_rule_dedupe UNIQUE (rule, dedupe_key)
        )
        """
    )


def _create_reads() -> None:
    op.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {READS} (
            alert_id BIGINT NOT NULL REFERENCES {EVENTS}(id) ON DELETE CASCADE,
            user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            read_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (alert_id, user_id)
        )
        """
    )


def downgrade() -> None:
    """回退：先删已读再删告警（外键方向），告警只是可观测性数据，无业务数据损失。
    离线模式（--sql）与 upgrade 对称：查不了系统表，直接输出 DDL（IF EXISTS 保证可重复执行）。"""
    if op.get_context().as_sql or _table_exists(op.get_bind(), READS):
        op.execute(f"DROP TABLE IF EXISTS {READS}")
    if op.get_context().as_sql or _table_exists(op.get_bind(), EVENTS):
        op.execute(f"DROP TABLE IF EXISTS {EVENTS}")
