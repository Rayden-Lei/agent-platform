"""tools.group_name：工具分组（docs/15 RS-07，FR-089）。

改什么
------
`tools` 加一列 `group_name`（可空文本，64 字）。

为什么
------
从接口文档一次能导入几十个工具，全混在一张列表里找不到；按"来自哪份文档 / 哪个系统"分组后可以整组筛选。
内容由导入时填写（默认取文档标题）或在工具表单里手填，留空表示未分组。

影响
----
只加可空列，不改存量行，不需要回填。旧代码不读写它。
工具总量很小（百级），筛选走全表扫描即可，不建索引。

执行后必做
----------
重启后端（模型声明在 app/db/models.py 的 Tool）。**先迁移再部署新代码**，否则查询 tools 直接报缺列。

幂等
----
ADD COLUMN IF NOT EXISTS；支持离线模式（--sql）。

执行：cd backend && ENV_FILE=.env.local .venv/bin/alembic upgrade head
"""
from typing import Sequence, Union

from alembic import op

# revision id 必须 ≤32 字符：alembic_version.version_num 是 VARCHAR(32)
revision: str = "20261225_080000_tool_group"
down_revision: Union[str, Sequence[str], None] = "20261225_070000_tool_calls"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("SET lock_timeout = '5s'")
    op.execute("ALTER TABLE tools ADD COLUMN IF NOT EXISTS group_name VARCHAR(64) NULL")


def downgrade() -> None:
    """回退会丢掉分组信息；工具本身不受影响。"""
    op.execute("SET lock_timeout = '5s'")
    op.execute("ALTER TABLE tools DROP COLUMN IF EXISTS group_name")
