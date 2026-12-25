"""tool_calls：每次工具调用留一行（docs/15 RS-09，FR-090）。

改什么
------
新建 `tool_calls` 表与三个索引：按工具看最近调用、按运行看用了哪些工具、按时间统计与清理。

为什么
------
此前工具调用只随助手消息存、截到 200 字，工作流与工具页测试的调用完全不留痕：
"这个工具最近好不好用、失败在哪、谁在调"都答不出来。

影响
----
只建新表，不动存量表。旧代码不读写它。单行很小（参数与结果各留约 2000 字），
超过 TOOL_CALL_RETENTION_DAYS（默认 90 天）的由每日清理删掉。

执行后必做
----------
重启后端（模型声明在 app/db/models.py 的 ToolCall）。**先迁移再部署新代码**。

幂等
----
建表与建索引都带 IF NOT EXISTS；支持离线模式（--sql）。

执行：cd backend && ENV_FILE=.env.local .venv/bin/alembic upgrade head
"""
from typing import Sequence, Union

from alembic import op

# revision id 必须 ≤32 字符：alembic_version.version_num 是 VARCHAR(32)
revision: str = "20261225_070000_tool_calls"
down_revision: Union[str, Sequence[str], None] = "20261225_060000_run_node_title"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS tool_calls (
            id BIGSERIAL PRIMARY KEY,
            tool_id BIGINT NULL,
            tool_name VARCHAR(128) NOT NULL,
            source VARCHAR(16) NOT NULL,
            run_id BIGINT NULL,
            agent_id BIGINT NULL,
            status VARCHAR(16) NOT NULL,
            arguments TEXT NULL,
            result TEXT NULL,
            error TEXT NULL,
            duration_ms INTEGER NOT NULL DEFAULT 0,
            started_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_tool_calls_tool_id_id ON tool_calls (tool_id, id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_tool_calls_run_id_id ON tool_calls (run_id, id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_tool_calls_started_at ON tool_calls (started_at)")


def downgrade() -> None:
    """回退会丢掉全部工具调用记录；它们只供排查与统计，业务数据不受影响。"""
    op.execute("SET lock_timeout = '5s'")
    op.execute("DROP TABLE IF EXISTS tool_calls")
