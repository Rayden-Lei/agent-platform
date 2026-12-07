"""run_first_token：运行记录记用户感受到的首字耗时（docs/15 OP-07）。

改什么
------
`runs` 加一列 `first_token_ms INTEGER NULL`：从本轮开始处理到第一个正文分片的毫秒数，
由对话执行器在成功收尾时写入（run_service.set_first_token_ms，单条 UPDATE）。

为什么
------
此前 `state.first_token_ms` 只打进日志，运行记录里没有这一列，统计页算不出平均 / P95 首字；
`llm_calls.first_token_ms` 是单次模型调用的首 token（不含检索），不是用户感受到的首字。

影响
----
- 只加列、不回填：存量运行一律 NULL，统计时排除。
- 失败 / 取消 / 工作流运行不写，保持 NULL，避免把半截流算进平均值。
- 旧代码（未升级的实例）不读写这一列，部署窗口内可共存。

执行后必做
----------
重启后端（代码与表要同时到位；模型声明在 app/db/models.py 的 Run）。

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
revision: str = "20261207_010000_run_first_token"
# 串在定时任务触发记录迁移之后，保持单 head
down_revision: Union[str, Sequence[str], None] = "20261206_235000_schedule_fires"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "runs"
COLUMN = "first_token_ms"


def _column_exists(bind, table: str, column: str) -> bool:
    return bind.execute(
        sa.text("SELECT 1 FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = :t AND column_name = :c"),
        {"t": table, "c": column},
    ).scalar() is not None


def upgrade() -> None:
    if not op.get_context().as_sql and _column_exists(op.get_bind(), TABLE, COLUMN):
        return
    op.execute(f"ALTER TABLE {TABLE} ADD COLUMN IF NOT EXISTS {COLUMN} INTEGER")


def downgrade() -> None:
    """回退：删列会丢掉已采集的首字耗时。它只是观测数据，代码回退后不再读写，无业务数据损失。"""
    if not op.get_context().as_sql and not _column_exists(op.get_bind(), TABLE, COLUMN):
        return
    op.execute(f"ALTER TABLE {TABLE} DROP COLUMN IF EXISTS {COLUMN}")
