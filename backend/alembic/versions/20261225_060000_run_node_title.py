"""run_node_title：节点日志记下当时的节点名称（docs/15 WF-08，FR-079）。

改什么
------
`run_nodes` 加 `node_title`（VARCHAR(32)，可空）。

为什么
------
画布上的节点从 2026-12-25 起可以起名字，运行详情按名字显示才看得懂（节点编号是 node_1764900000000 这种）。
名字存一份快照而不是回头查图：编辑器试运行跑的是没保存的草稿，查不到当时那张图；改名以后旧记录也该显示旧名字。
空（NULL）= 没起名字，或这条日志早于这一列，页面退回显示节点编号。

影响
----
只加可空列，PG 只改元数据；存量行为 NULL。旧代码不读写这一列。

执行后必做
----------
重启后端（模型声明在 app/db/models.py 的 RunNode）。**先迁移再部署新代码**。

幂等
----
加列带 IF NOT EXISTS；支持离线模式（--sql）。

执行：cd backend && ENV_FILE=.env.local .venv/bin/alembic upgrade head
"""
from typing import Sequence, Union

from alembic import op

# revision id 必须 ≤32 字符：alembic_version.version_num 是 VARCHAR(32)
revision: str = "20261225_060000_run_node_title"
down_revision: Union[str, Sequence[str], None] = "20261225_050000_msg_suggestions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("SET lock_timeout = '5s'")  # 拿不到锁就报错退出，不让后到的读写堵在它后面
    op.execute("ALTER TABLE run_nodes ADD COLUMN IF NOT EXISTS node_title VARCHAR(32) NULL")


def downgrade() -> None:
    """回退：运行详情退回显示节点编号，日志本身不受影响。"""
    op.execute("SET lock_timeout = '5s'")
    op.execute("ALTER TABLE run_nodes DROP COLUMN IF EXISTS node_title")
