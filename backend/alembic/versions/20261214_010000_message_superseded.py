"""message_superseded：消息加失效时间，支撑"重新生成"不重复存问题（docs/15 CH-06 的重新生成部分，D-23）。

改什么
------
`messages` 加一列 `superseded_at TIMESTAMPTZ NULL`：对话请求带 regenerate=true 时，最后一条用户消息之后的
回答写入失效时间（行保留，线性失效标记，不做分支树）。

为什么
------
此前"重新生成"在后端没有对应语义，前端只能把上一个问题重发一遍：会话里多一条一模一样的用户消息、旧回答也留着，
刷新后是"两问两答"，模型下一轮还会看到被否定的旧回答（2026-12-14 使用者反馈，docs/15 2.3 第 8 条）。

影响
----
- 只加列、不回填：存量消息一律 NULL（有效），行为与改造前一致。历史上靠"重发"产生的重复问答无法区分，保持原样。
- 查询口径：上下文、GET messages、导出、消息数、最后一条预览都只取 superseded_at IS NULL 的消息。
  会话里按 conversation_id 过滤已有索引，失效消息是少数，不另建索引。
- 旧代码（未升级实例）不读写这一列：部署窗口内旧实例仍会把失效消息当有效消息展示，新实例上线后恢复正常，无数据损坏。

执行后必做
----------
重启后端（代码与表同时到位；模型声明在 app/db/models.py 的 Message）。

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
revision: str = "20261214_010000_msg_superseded"
down_revision: Union[str, Sequence[str], None] = "20261207_040000_doc_chunk_rules"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "messages"
COLUMN = "superseded_at"


def _column_exists(bind, table: str, column: str) -> bool:
    return bind.execute(
        sa.text("SELECT 1 FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = :t AND column_name = :c"),
        {"t": table, "c": column},
    ).scalar() is not None


def upgrade() -> None:
    if not op.get_context().as_sql and _column_exists(op.get_bind(), TABLE, COLUMN):
        return
    op.execute(f"ALTER TABLE {TABLE} ADD COLUMN IF NOT EXISTS {COLUMN} TIMESTAMPTZ")


def downgrade() -> None:
    """回退：删列会丢掉失效标记，被替换的旧回答会重新出现在历史里（与改造前一样"两问两答"），不丢消息本身。"""
    if not op.get_context().as_sql and not _column_exists(op.get_bind(), TABLE, COLUMN):
        return
    op.execute(f"ALTER TABLE {TABLE} DROP COLUMN IF EXISTS {COLUMN}")
