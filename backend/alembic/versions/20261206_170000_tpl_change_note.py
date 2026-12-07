"""tpl_change_note：提示词模板版本记变更说明（docs/15 RS-13）。

改什么
------
`prompt_template_versions` 加一列 `change_note VARCHAR(500) NULL`：记录这次升版本时作者写的变更说明；
回滚产生的新版本写「回滚到 v{N}」。历史版本没有说明，留空。

为什么
------
模板改版后，版本历史里只有内容与作者，看不出"为什么改"。运营与审计需要一眼看到每次改版的意图；
回滚也应说明来源版本，避免把回滚误当成一次正常改版。

影响
----
- 只加列、不改现有数据：存量版本 `change_note` 为空。
- 不影响模板升版本判定：仍然只有 content / variables 变化才 version + 1。

执行后必做
----------
重启后端（代码与表要同时到位；模型声明在 app/db/models.py 的 PromptTemplateVersion）。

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
revision: str = "20261206_170000_tpl_change_note"
# 串在会话反馈迁移之后，保持单 head
down_revision: Union[str, Sequence[str], None] = "20261206_140000_conv_feedback"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "prompt_template_versions"
COLUMN = "change_note"


def _column_exists(bind, table: str, column: str) -> bool:
    return bind.execute(
        sa.text("SELECT 1 FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = :t AND column_name = :c"),
        {"t": table, "c": column},
    ).scalar() is not None


def upgrade() -> None:
    if not op.get_context().as_sql and _column_exists(op.get_bind(), TABLE, COLUMN):
        return
    op.execute(f"ALTER TABLE {TABLE} ADD COLUMN IF NOT EXISTS {COLUMN} VARCHAR(500) NULL")


def downgrade() -> None:
    """回退：删列会丢掉各版本的变更说明。说明只是辅助信息，代码回退后不再读写它，无业务数据损失。"""
    if not op.get_context().as_sql and not _column_exists(op.get_bind(), TABLE, COLUMN):
        return
    op.execute(f"ALTER TABLE {TABLE} DROP COLUMN IF EXISTS {COLUMN}")
