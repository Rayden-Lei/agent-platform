"""model_caps：模型能力标签与上下文长度（docs/15 RS-02）。

改什么
------
`models` 加两列：
- `capabilities JSONB NOT NULL DEFAULT '[]'`：能力标签，取值只允许 vision（图片理解）/ tools（工具调用）/
  reasoning（深度思考），服务端去重保序；
- `context_window INTEGER NULL`：上下文窗口上限（token，1～2000000），未配置为空。

为什么
------
模型列表只有名字与价格，选型时看不出"能不能看图片、会不会调工具、上下文有多大"；
新建智能体与系统默认模型也需要按能力去挑。能力与窗口都是模型的静态属性，跟着配置走。

影响
----
- 只加列、不改现有数据：存量模型 `capabilities` 为空数组、`context_window` 为空。
- 不改运行时的模型调用参数与熔断逻辑；能力标签目前只用于展示与筛选。

执行后必做
----------
重启后端（代码与表要同时到位；模型声明在 app/db/models.py 的 ModelConfig）。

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
revision: str = "20261206_220000_model_caps"
# 知识库切片控制那笔迁移之后；并行批次提交时按实际链序再校
down_revision: Union[str, Sequence[str], None] = "20261207_020000_alert_events"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "models"
COLUMNS = {
    "capabilities": "JSONB NOT NULL DEFAULT '[]'::jsonb",
    "context_window": "INTEGER NULL",
}


def _column_exists(bind, table: str, column: str) -> bool:
    return bind.execute(
        sa.text("SELECT 1 FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = :t AND column_name = :c"),
        {"t": table, "c": column},
    ).scalar() is not None


def upgrade() -> None:
    bind = op.get_bind()
    for column, ddl in COLUMNS.items():
        if not op.get_context().as_sql and _column_exists(bind, TABLE, column):
            continue
        op.execute(f"ALTER TABLE {TABLE} ADD COLUMN IF NOT EXISTS {column} {ddl}")


def downgrade() -> None:
    """回退：删列会丢掉已录入的能力标签与上下文长度。代码回退后不再读写它们，无业务数据损失。"""
    bind = op.get_bind()
    for column in COLUMNS:
        if not op.get_context().as_sql and not _column_exists(bind, TABLE, column):
            continue
        op.execute(f"ALTER TABLE {TABLE} DROP COLUMN IF EXISTS {column}")
