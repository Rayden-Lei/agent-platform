"""doc_chunk_rules：文档记分段规则快照（docs/15 KB-05，FR-068）。

改什么
------
`documents` 加一列 `chunk_rules JSONB NULL`：process 接口按用户提交的规则处理文档时写入整份规则快照。

为什么
------
知识库上的 chunk_size / chunk_overlap 随时可改，而文档续处理靠"重新解析后总数与上次一致"判定能否接着做
（pipeline._resume_start）。不把规则钉在文档上，改一次库参数就会让所有中断的文档总数对不上、整篇重做；
更糟的是用新参数接着旧进度会错位。重新解析也读快照，保证同一篇文档前后两次切法一致。

影响
----
- 只加列、不回填：存量文档一律 NULL，处理时按知识库当前 chunk_size / chunk_overlap + 其余默认规则
  （即改造前的现状），切片结果逐字节不变。
- 老上传方式（不带 auto_process）也不写快照，同样按现状处理。
- 旧代码（未升级实例）不读写这一列，部署窗口内可共存。

执行后必做
----------
重启后端（代码与表同时到位；模型声明在 app/db/models.py 的 Document）。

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
revision: str = "20261207_040000_doc_chunk_rules"
# 现状的 head 是告警事件迁移；提交时由主导按当时的 head 校准
down_revision: Union[str, Sequence[str], None] = "20261207_030000_alert_webhooks"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "documents"
COLUMN = "chunk_rules"


def _column_exists(bind, table: str, column: str) -> bool:
    return bind.execute(
        sa.text("SELECT 1 FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = :t AND column_name = :c"),
        {"t": table, "c": column},
    ).scalar() is not None


def upgrade() -> None:
    if not op.get_context().as_sql and _column_exists(op.get_bind(), TABLE, COLUMN):
        return
    op.execute(f"ALTER TABLE {TABLE} ADD COLUMN IF NOT EXISTS {COLUMN} JSONB")


def downgrade() -> None:
    """回退：删列会丢掉各文档的分段规则快照。代码回退后按知识库当前参数处理，可重建，无业务数据损失。"""
    if not op.get_context().as_sql and not _column_exists(op.get_bind(), TABLE, COLUMN):
        return
    op.execute(f"ALTER TABLE {TABLE} DROP COLUMN IF EXISTS {COLUMN}")
