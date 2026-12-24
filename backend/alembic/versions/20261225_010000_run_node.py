"""run_node：运行记录记下是哪台机器的哪个进程在执行，重启后只收尾自己留下的（docs/15 OP-10、WF-05）。

改什么
------
`runs` 加一列 `node VARCHAR(128) NULL`，值为"主机名/进程号"。存量行保持 NULL（不知道是谁执行的，不猜）。

为什么
------
进程被杀（部署、OOM、Ctrl-C）时正在执行的运行没人收尾，会永远停在 running：工作台一直报"卡住"、
每条再产生一条告警、所在会话一小时内不能继续发消息。启动时把"执行它的进程已经不在了"的运行收尾掉，
就需要知道是谁在执行；共享库上本机与服务器各跑一个后端，不能互相收掉对方正在跑的。

影响
----
只加可空列，PG 只改元数据；旧代码不读写这一列，写入时为 NULL，照旧由人工"标记失败"处置。

执行后必做
----------
重启后端（模型声明在 app/db/models.py 的 Run）。**先迁移再部署新代码**：新代码建运行记录时写这一列，列不存在就是 500。

幂等
----
加列前查 information_schema.columns，DDL 同时带 IF NOT EXISTS；离线模式（--sql）跳过探测直接输出 DDL。

执行：cd backend && ENV_FILE=.env.local .venv/bin/alembic upgrade head
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision id 必须 ≤32 字符：alembic_version.version_num 是 VARCHAR(32)
revision: str = "20261225_010000_run_node"
down_revision: Union[str, Sequence[str], None] = "20261224_230000_agent_chat_cfg"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "runs"
COLUMN = "node"


def _column_exists(bind, table: str, column: str) -> bool:
    return bind.execute(
        sa.text("SELECT 1 FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = :t AND column_name = :c"),
        {"t": table, "c": column},
    ).scalar() is not None


def upgrade() -> None:
    op.execute("SET lock_timeout = '5s'")  # 拿不到锁就报错退出，不让后到的读写堵在它后面
    if not op.get_context().as_sql and _column_exists(op.get_bind(), TABLE, COLUMN):
        return
    op.execute(f"ALTER TABLE {TABLE} ADD COLUMN IF NOT EXISTS {COLUMN} VARCHAR(128)")


def downgrade() -> None:
    """回退：只丢"谁执行的"这一项信息，运行记录本身不变；启动收尾随旧代码一起消失。"""
    op.execute("SET lock_timeout = '5s'")
    op.execute(f"ALTER TABLE {TABLE} DROP COLUMN IF EXISTS {COLUMN}")
