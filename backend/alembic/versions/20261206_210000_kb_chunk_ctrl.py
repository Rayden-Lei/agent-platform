"""kb_chunk_ctrl：切片与文档人工干预（docs/15 KB-04 / D-29）。

改什么
------
- `document_chunks` 加四列：
  - `is_enabled BOOLEAN NOT NULL DEFAULT true`：停用的切片不参与两路召回；
  - `source VARCHAR(16) NOT NULL DEFAULT 'parsed'`：`parsed` 解析产物 / `manual` 人工新增；
  - `updated_at TIMESTAMPTZ NULL`：最近一次人工修改时间；
  - `updated_by BIGINT NULL REFERENCES users(id) ON DELETE SET NULL`：最近一次修改人，账号删了留空。
- `documents` 加 `is_enabled BOOLEAN NOT NULL DEFAULT true`：停用的文档整篇不参与检索。

为什么
------
切片此前只读：解析错的内容改不了、要补的 FAQ 只能靠再传一份文件；召回也无法临时屏蔽某几片或某篇文档。
人工新增的切片必须与解析产物区分开，否则重新解析 / 续处理会把它们一起清掉（D-29 选 B：保留人工资产）。

影响
----
- 存量数据全部落在默认值上：切片 `is_enabled=true / source='parsed'`，文档 `is_enabled=true`，行为与改造前一致。
- **不重写表**：PG 11+ 给已有表加带常量默认值的列只改元数据（`attmissingval`），
  存量约 12 万行切片不会因此被整表重写，迁移秒级完成。
- `documents.chunk_count` 语义不变（仍只统计解析写入的切片，处理进度据此计算）；
  人工切片数由接口另算 `manual_chunk_count`，不落列。

执行后必做
----------
重启后端（代码与表要同时到位；模型声明在 app/db/models.py 的 Document / DocumentChunk）。

幂等
----
- 每个列加之前查 information_schema.columns，已存在则跳过；DDL 同时带 IF NOT EXISTS。
- 外键约束按 pg_constraint 里的名字判存在，已存在则跳过。
- 离线模式（--sql）没有连接，查不了系统表：跳过探测直接输出 DDL，供 review 用。

执行：cd backend && ENV_FILE=.env.local .venv/bin/alembic upgrade head
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision id 必须 ≤32 字符：alembic_version.version_num 是 VARCHAR(32)
revision: str = "20261206_210000_kb_chunk_ctrl"
# 串在提示词模板变更说明之后，保持单 head
down_revision: Union[str, Sequence[str], None] = "20261206_170000_tpl_change_note"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CHUNK_FK = "document_chunks_updated_by_fkey"


def _column_exists(bind, table: str, column: str) -> bool:
    return bind.execute(
        sa.text("SELECT 1 FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = :t AND column_name = :c"),
        {"t": table, "c": column},
    ).scalar() is not None


def _constraint_exists(bind, table: str, name: str) -> bool:
    return bind.execute(
        sa.text("SELECT 1 FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid "
                "JOIN pg_namespace n ON n.oid = t.relnamespace "
                "WHERE n.nspname = current_schema() AND t.relname = :t AND c.conname = :n"),
        {"t": table, "n": name},
    ).scalar() is not None


def upgrade() -> None:
    bind = op.get_bind()
    offline = op.get_context().as_sql

    # document_chunks：启停、来源、修改时间与修改人
    if offline or not _column_exists(bind, "document_chunks", "is_enabled"):
        op.execute("ALTER TABLE document_chunks ADD COLUMN IF NOT EXISTS is_enabled BOOLEAN NOT NULL DEFAULT true")
    if offline or not _column_exists(bind, "document_chunks", "source"):
        op.execute("ALTER TABLE document_chunks ADD COLUMN IF NOT EXISTS source VARCHAR(16) NOT NULL DEFAULT 'parsed'")
    if offline or not _column_exists(bind, "document_chunks", "updated_at"):
        op.execute("ALTER TABLE document_chunks ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NULL")
    if offline or not _column_exists(bind, "document_chunks", "updated_by"):
        op.execute("ALTER TABLE document_chunks ADD COLUMN IF NOT EXISTS updated_by BIGINT NULL")
    if offline or not _constraint_exists(bind, "document_chunks", CHUNK_FK):
        op.execute(f"ALTER TABLE document_chunks ADD CONSTRAINT {CHUNK_FK} "
                   "FOREIGN KEY (updated_by) REFERENCES users(id) ON DELETE SET NULL")

    # documents：整篇启停
    if offline or not _column_exists(bind, "documents", "is_enabled"):
        op.execute("ALTER TABLE documents ADD COLUMN IF NOT EXISTS is_enabled BOOLEAN NOT NULL DEFAULT true")


def downgrade() -> None:
    """回退：删列会丢掉启停、来源与人工修改痕迹。代码回退后这些字段不再被读写；
    人工新增的切片仍在表里（回退不会删除数据），只是重新解析时不再区分来源。"""
    bind = op.get_bind()
    offline = op.get_context().as_sql
    # 删 updated_by 时外键随之删除，不必单独 DROP CONSTRAINT
    for table, column in (("document_chunks", "updated_by"), ("document_chunks", "updated_at"),
                          ("document_chunks", "source"), ("document_chunks", "is_enabled"),
                          ("documents", "is_enabled")):
        if offline or _column_exists(bind, table, column):
            op.execute(f"ALTER TABLE {table} DROP COLUMN IF EXISTS {column}")
