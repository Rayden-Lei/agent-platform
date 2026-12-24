"""msg_suggestions：回答可以缓存一份"接着可以问"的追问建议（docs/15 CH-16，FR-064）。

改什么
------
`messages` 加 `suggested_questions`（JSONB，可空）。

为什么
------
追问建议在回答结束之后另外调一次模型得到。结果记在那条回答上：刷新页面直接显示，
重复请求同一条回答也不会再调一次模型、再花一次钱。
空（NULL）= 还没生成过，`[]` = 生成过但没有合适的，两者含义不同，所以不设默认值。

影响
----
只加可空列，PG 只改元数据；存量行为 NULL。旧代码不读写这一列。

执行后必做
----------
重启后端（模型声明在 app/db/models.py 的 Message）。**先迁移再部署新代码**。

幂等
----
加列带 IF NOT EXISTS；支持离线模式（--sql）。

执行：cd backend && ENV_FILE=.env.local .venv/bin/alembic upgrade head
"""
from typing import Sequence, Union

from alembic import op

# revision id 必须 ≤32 字符：alembic_version.version_num 是 VARCHAR(32)
revision: str = "20261225_050000_msg_suggestions"
down_revision: Union[str, Sequence[str], None] = "20261225_040000_agent_chat_set"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("SET lock_timeout = '5s'")  # 拿不到锁就报错退出，不让后到的读写堵在它后面
    op.execute("ALTER TABLE messages ADD COLUMN IF NOT EXISTS suggested_questions JSONB NULL")


def downgrade() -> None:
    """回退：丢掉已经生成的追问建议，回答本身不受影响。"""
    op.execute("SET lock_timeout = '5s'")
    op.execute("ALTER TABLE messages DROP COLUMN IF EXISTS suggested_questions")
