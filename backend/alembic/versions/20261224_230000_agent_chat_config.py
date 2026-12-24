"""agent_chat_config：智能体加对话侧配置 chat_config，先放开场白与开场问题（docs/15 AG-06，FR-053）。

改什么
------
- `agents` 加一列 `chat_config JSONB NOT NULL DEFAULT '{}'`；
- `agent_versions.snapshot` 里没有 `chat_config` 键的行，补上"未设置"的值
  `{"opening_statement": "", "starter_questions": []}`（已有该键的行不动）。

为什么
------
- 开场白、开场问题以及后续的对话设置（AG-08 / AG-10）放进同一个 JSON 列，一起校验、一起进快照（docs/15 1.2 冲突裁决）。
- 快照字段清单（runtime/agent_config.SNAPSHOT_FIELDS）加了 chat_config，存量快照要与新快照同形，
  做法与 2026-11-05 补 skill_ids 相同：存量数据由迁移补齐，不靠运行时猜。

影响
----
- 加带常量默认值的 NOT NULL 列在 PG 11+ 只改元数据，不重写表。
- 存量智能体都没有开场白，草稿与线上快照补的是同一个"未设置"，不会冒出"有未发布修改"。
- 旧代码（未升级实例）不读写这一列、也不看快照里多出来的键；部署窗口内旧代码发布出的新版本缺这个键，
  读取时按"未设置"处理，不影响回答。

执行后必做
----------
重启后端（模型声明在 app/db/models.py 的 Agent）。**先迁移再部署新代码**：新代码读这一列，列不存在就是 500。

幂等
----
- 加列前查 information_schema.columns，DDL 同时带 IF NOT EXISTS；补键只更新缺键的行，重复执行影响 0 行。
- 离线模式（--sql）没有连接，查不了系统表：跳过探测直接输出 SQL，供 review 用。

执行：cd backend && ENV_FILE=.env.local .venv/bin/alembic upgrade head
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision id 必须 ≤32 字符：alembic_version.version_num 是 VARCHAR(32)
revision: str = "20261224_230000_agent_chat_cfg"
down_revision: Union[str, Sequence[str], None] = "20261214_020000_msg_status"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "agents"
COLUMN = "chat_config"


def _column_exists(bind, table: str, column: str) -> bool:
    return bind.execute(
        sa.text("SELECT 1 FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = :t AND column_name = :c"),
        {"t": table, "c": column},
    ).scalar() is not None


def upgrade() -> None:
    offline = op.get_context().as_sql
    bind = None if offline else op.get_bind()
    # 拿不到 agents 的锁就报错退出：排队等锁期间，后到的读写都会堵在它后面
    op.execute("SET lock_timeout = '5s'")
    if offline or not _column_exists(bind, TABLE, COLUMN):
        op.execute(f"ALTER TABLE {TABLE} ADD COLUMN IF NOT EXISTS {COLUMN} JSONB NOT NULL DEFAULT '{{}}'::jsonb")
    # 用 jsonb_build_object 而不是 JSON 字面量：字面量里的冒号会被 SQLAlchemy 当成绑定参数
    op.execute(
        "UPDATE agent_versions SET snapshot = snapshot || jsonb_build_object('chat_config', "
        "jsonb_build_object('opening_statement', '', 'starter_questions', jsonb_build_array())) "
        "WHERE jsonb_exists(snapshot, 'chat_config') IS FALSE"
    )


def downgrade() -> None:
    """回退：删列会丢掉草稿里已配置的开场白与开场问题；已发布版本的快照保留 chat_config 键（旧代码不读，重新升级后仍有效）。"""
    op.execute("SET lock_timeout = '5s'")
    op.execute(f"ALTER TABLE {TABLE} DROP COLUMN IF EXISTS {COLUMN}")
