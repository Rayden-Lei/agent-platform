"""node_attempt：工作流节点日志记第几次尝试（docs/15 WF-10）。

改什么
------
`run_nodes` 加一列 `attempt INTEGER NOT NULL DEFAULT 1`：配了失败重试的节点每次尝试各留一条日志，
从 1 开始；被 on_error=default / branch 接住的那次状态记为 exception，页面据此显示"第 N 次"。

为什么
------
此前一个节点只写一条日志：失败重试后看不到试过几次、每次错在哪；失败被默认输出兜住时也看不出来。

影响
----
- 只加列、不改现有数据：存量日志 `attempt` 一律为 1，与"每个节点一条日志"的旧行为一致。
- 旧代码（未升级的实例）不读这一列，部署窗口内可共存。

执行后必做
----------
重启后端（代码与表要同时到位；模型声明在 app/db/models.py 的 RunNode）。

幂等
----
- 加列前查 information_schema.columns，已存在则跳过；DDL 同时带 IF NOT EXISTS。
- 离线模式（--sql）没有连接，查不了系统表：跳过探测直接输出 DDL，供 review 用。

执行：cd backend && ENV_FILE=.env.local .venv/bin/alembic upgrade head
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision id 必须 ≤32 字符：alembic_version.version_num 是 VARCHAR(32)
revision: str = "20261206_230000_node_attempt"
# 按提交顺序串在知识库切片管理迁移之后，保持单 head
down_revision: Union[str, Sequence[str], None] = "20261206_210000_kb_chunk_ctrl"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "run_nodes"
COLUMN = "attempt"


def _column_exists(bind, table: str, column: str) -> bool:
    return bind.execute(
        sa.text("SELECT 1 FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = :t AND column_name = :c"),
        {"t": table, "c": column},
    ).scalar() is not None


def upgrade() -> None:
    if not op.get_context().as_sql and _column_exists(op.get_bind(), TABLE, COLUMN):
        return
    op.execute(f"ALTER TABLE {TABLE} ADD COLUMN IF NOT EXISTS {COLUMN} INTEGER NOT NULL DEFAULT 1")


def downgrade() -> None:
    """回退：删列会丢掉"第几次尝试"的信息。它只是展示用的辅助信息，代码回退后不再读写它，无业务数据损失。"""
    if not op.get_context().as_sql and not _column_exists(op.get_bind(), TABLE, COLUMN):
        return
    op.execute(f"ALTER TABLE {TABLE} DROP COLUMN IF EXISTS {COLUMN}")
