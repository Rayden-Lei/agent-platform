"""message_status：消息加结束状态与错误文案，失败、停止的回答也落库（docs/15 CH-06 的消息状态部分）。

改什么
------
`messages` 加两列：
- `status VARCHAR(16) NOT NULL DEFAULT 'complete'`，取值 complete / cancelled / failed（CHECK 约束兜底）；
- `error TEXT NULL`：failed 时给使用者看的错误文案（已脱敏，不含堆栈与内部地址），其余为空。

为什么
------
此前一轮失败时不落助手消息，"[错误] …"只拼在前端的正文里：刷新后只剩一条孤零零的问题，看不出这轮失败过；
被停止的回答落了库但和正常答完的分不出来（docs/15 2.3 第 8 条、CH-06）。

影响
----
- 存量消息一律 complete：历史上被停止的回答无法区分，按 complete 处理（docs/15 CH-06 已写明）。
- 加带常量默认值的 NOT NULL 列在 PG 11+ 只改元数据，不重写表；CHECK 约束要扫一遍 messages 校验（存量全是默认值，必过）。
- 旧代码（未升级实例）不读写这两列：插入时取默认值 complete，部署窗口内的失败轮次照旧不落消息，无数据损坏。

执行后必做
----------
重启后端（模型声明在 app/db/models.py 的 Message）。**先迁移再部署新代码**：新代码读写这两列，列不存在就是 500。

幂等
----
- 加列前查 information_schema.columns，加约束前查 pg_constraint，已存在则跳过；DDL 同时带 IF NOT EXISTS。
- 离线模式（--sql）没有连接，查不了系统表：跳过探测直接输出 DDL，供 review 用。

执行：cd backend && ENV_FILE=.env.local .venv/bin/alembic upgrade head
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision id 必须 ≤32 字符：alembic_version.version_num 是 VARCHAR(32)
revision: str = "20261214_020000_msg_status"
down_revision: Union[str, Sequence[str], None] = "20261214_010000_msg_superseded"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "messages"
CHECK_NAME = "ck_messages_status"


def _column_exists(bind, table: str, column: str) -> bool:
    return bind.execute(
        sa.text("SELECT 1 FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = :t AND column_name = :c"),
        {"t": table, "c": column},
    ).scalar() is not None


def _constraint_exists(bind, name: str) -> bool:
    return bind.execute(sa.text("SELECT 1 FROM pg_constraint WHERE conname = :n"), {"n": name}).scalar() is not None


def upgrade() -> None:
    offline = op.get_context().as_sql
    bind = None if offline else op.get_bind()
    if offline or not _column_exists(bind, TABLE, "status"):
        op.execute(f"ALTER TABLE {TABLE} ADD COLUMN IF NOT EXISTS status VARCHAR(16) NOT NULL DEFAULT 'complete'")
    if offline or not _column_exists(bind, TABLE, "error"):
        op.execute(f"ALTER TABLE {TABLE} ADD COLUMN IF NOT EXISTS error TEXT")
    if offline or not _constraint_exists(bind, CHECK_NAME):
        op.execute(f"ALTER TABLE {TABLE} ADD CONSTRAINT {CHECK_NAME} CHECK (status IN ('complete', 'cancelled', 'failed'))")


def downgrade() -> None:
    """回退：删两列后失败轮次留下的助手消息会变成"普通回答"（正文是已生成的部分，可能为空），不丢消息本身。"""
    op.execute(f"ALTER TABLE {TABLE} DROP CONSTRAINT IF EXISTS {CHECK_NAME}")
    op.execute(f"ALTER TABLE {TABLE} DROP COLUMN IF EXISTS error")
    op.execute(f"ALTER TABLE {TABLE} DROP COLUMN IF EXISTS status")
