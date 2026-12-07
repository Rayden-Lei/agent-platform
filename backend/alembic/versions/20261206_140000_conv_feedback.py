"""conv_feedback：会话管理（置顶 / 标题来源）与助手回答的赞 / 踩（docs/15 CH-11、CH-09）。

改什么
------
1. `conversations` 加两列：
   - `pinned_at` TIMESTAMPTZ NULL：非空即置顶，列表按它倒序排在最前；
   - `title_source` VARCHAR(16) NOT NULL DEFAULT 'auto'：auto = 自动取首句，user = 用户改过（之后自动起标题不覆盖）。
2. 新建表 `message_feedbacks`：一条助手消息一条反馈（`message_id` 唯一），
   `rating` 只允许 like / dislike（CHECK），`reasons` JSONB 默认 '[]'，`comment` ≤500。
   `message_id` / `conversation_id` 都随父行 CASCADE 删除，反馈不会留下孤儿。

为什么
------
CH-11 需要会话置顶、重命名（含"以后自动起标题不能覆盖用户改的名字"）与批量删除、导出；
CH-09 需要用户对助手回答点贊 / 踩并记录原因。现有表没有这些列 / 表。

影响
----
- 只加列、加表，不改现有数据：存量会话 `pinned_at` 为空（不置顶）、`title_source` 取默认 auto。
- 反馈随消息或会话删除级联消失；删会话不会留下孤儿反馈。
- 改标题 / 置顶接口显式保留 `updated_at`（服务层），不会把会话顶到"最近活跃"排序最前。

执行后必做
----------
重启后端（代码与表要同时到位；模型声明在 app/db/models.py 的 Conversation 与 MessageFeedback）。

幂等
----
- 加列前查 information_schema.columns，已存在则跳过；DDL 同时带 IF NOT EXISTS。
- 建表前查 to_regclass，已存在则跳过（表、索引、约束都由后端的 create_all 或本 revision 建过都算）。
- 离线模式（--sql）没有连接，查不了系统表：跳过探测直接输出 DDL，供 review 用。

执行：cd backend && ENV_FILE=.env.local .venv/bin/alembic upgrade head
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision id 必须 ≤32 字符：alembic_version.version_num 是 VARCHAR(32)
revision: str = "20261206_140000_conv_feedback"
# 当前唯一 head（2026-11-18 的 agents.workflow_id 删除）之后
down_revision: Union[str, Sequence[str], None] = "20261118_213000_agents_wf_id"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "message_feedbacks"


def _column_exists(bind, table: str, column: str) -> bool:
    return bind.execute(
        sa.text("SELECT 1 FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = :t AND column_name = :c"),
        {"t": table, "c": column},
    ).scalar() is not None


def _table_exists(bind) -> bool:
    return bind.execute(sa.text("SELECT to_regclass(:t)"), {"t": TABLE}).scalar() is not None


def upgrade() -> None:
    # 与项目其他 DDL 一致：拿不到表锁就失败，而不是把查 conversations 的请求全堵在迁移后面
    op.execute("SET lock_timeout = '5s'")
    # 离线模式（--sql）没有连接，跳过探测直接输出 DDL
    if not op.get_context().as_sql:
        bind = op.get_bind()
        if not _column_exists(bind, "conversations", "pinned_at"):
            op.execute("ALTER TABLE conversations ADD COLUMN IF NOT EXISTS pinned_at timestamptz")
        if not _column_exists(bind, "conversations", "title_source"):
            op.execute("ALTER TABLE conversations ADD COLUMN IF NOT EXISTS title_source varchar(16) NOT NULL DEFAULT 'auto'")
        if _table_exists(bind):
            return
    else:
        op.execute("ALTER TABLE conversations ADD COLUMN IF NOT EXISTS pinned_at timestamptz")
        op.execute("ALTER TABLE conversations ADD COLUMN IF NOT EXISTS title_source varchar(16) NOT NULL DEFAULT 'auto'")

    op.create_table(
        TABLE,
        sa.Column("id", sa.BigInteger(), autoincrement=True, primary_key=True),
        sa.Column("message_id", sa.BigInteger(), sa.ForeignKey("messages.id", ondelete="CASCADE"), nullable=False),
        sa.Column("conversation_id", sa.BigInteger(), sa.ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("rating", sa.String(length=16), nullable=False),
        sa.Column("reasons", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("comment", sa.String(length=500), nullable=True),
        sa.Column("created_at", postgresql.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", postgresql.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("message_id", name="uq_message_feedbacks_message_id"),
        sa.CheckConstraint("rating IN ('like', 'dislike')", name="ck_message_feedbacks_rating"),
    )
    op.create_index("ix_message_feedbacks_conversation_id", TABLE, ["conversation_id"])


def downgrade() -> None:
    """可回退：删反馈表与两列。

    反馈是本次新增的功能数据，回退代码后不再有人读写；删表会丢已提交的评价，属可接受的数据损失。
    """
    op.execute("SET lock_timeout = '5s'")
    if not op.get_context().as_sql and not _table_exists(op.get_bind()):
        pass
    else:
        op.execute(f"DROP INDEX IF EXISTS ix_{TABLE}_conversation_id")
        op.execute(f"DROP TABLE IF EXISTS {TABLE}")
    op.execute("ALTER TABLE conversations DROP COLUMN IF EXISTS title_source")
    op.execute("ALTER TABLE conversations DROP COLUMN IF EXISTS pinned_at")
