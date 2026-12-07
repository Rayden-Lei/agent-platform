"""legacy_indexes：补齐 Alembic 接入前由历史脚本建的 3 个索引（app/db/models.py 同批补声明）。

改什么
------
- ix_runs_status_started_at ON runs (status, started_at)
- ix_api_keys_expires_at ON api_keys (expires_at) WHERE expires_at IS NOT NULL
- ix_tools_mcp_server_id ON tools (mcp_server_id)

为什么
------
这三个索引由 scripts/migrations/ 下的历史脚本建（20261107 mcp_servers、20261108 runs_status_index、
20261118 api_key_expires_at），模型里一直没有声明：
- 跑过历史脚本的库（服务器）有索引，但 `alembic check` 报模型与库漂移，autogenerate 会提议把它们删掉；
- 按 create_all + stamp 新建的库（本机、CI、新环境）没有这三个索引，工作台"卡住的运行""今日失败数"
  这类 状态 + 时间窗 查询退化成大范围扫描。
模型补声明解决新库与漂移；这条迁移给"已经 create_all 过、但缺索引"的存量库补上。

影响
----
- 已有索引的库（服务器）：IF NOT EXISTS，什么都不做。
- 缺索引的库：普通 CREATE INDEX 建索引期间会阻塞对应表的写入；runs 行数很大时放在低峰执行。

执行后必做
----------
无（只加索引，不改数据，也不改代码行为）。

幂等
----
全部 CREATE INDEX IF NOT EXISTS，重复执行无副作用；离线模式（--sql）照常输出 DDL。

回退
----
downgrade 什么都不做：多数存量库上这三个索引早于本迁移就存在（历史脚本建的），
回退时删掉它们会让库比升级前更差，也会与模型声明不一致。

执行：cd backend && ENV_FILE=.env.local .venv/bin/alembic upgrade head
"""
from typing import Sequence, Union

from alembic import op

# revision id 必须 ≤32 字符：alembic_version.version_num 是 VARCHAR(32)
revision: str = "20261207_015000_legacy_indexes"
# 串在首字耗时迁移之后，保持单 head
down_revision: Union[str, Sequence[str], None] = "20261207_010000_run_first_token"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# 定义与历史脚本逐字一致（名字、列序、部分索引条件），已有索引的库上 IF NOT EXISTS 才是真正的空操作
INDEXES = (
    "CREATE INDEX IF NOT EXISTS ix_runs_status_started_at ON runs (status, started_at)",
    "CREATE INDEX IF NOT EXISTS ix_api_keys_expires_at ON api_keys (expires_at) WHERE expires_at IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS ix_tools_mcp_server_id ON tools (mcp_server_id)",
)


def upgrade() -> None:
    for ddl in INDEXES:
        op.execute(ddl)


def downgrade() -> None:
    """不删索引：理由见文件头"回退"一节。"""
