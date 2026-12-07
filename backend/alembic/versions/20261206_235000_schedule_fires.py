"""schedule_fires：定时任务每次触发留痕（docs/15 OP-12）。

改什么
------
新增 `schedule_fires` 表：一次触发一条，记录触发方式（cron 定时 / manual 立即执行）、
应触发时刻（cron 取按 cron 反推的计划时刻、截到分钟，manual 取点击时刻）、状态（running / succeeded /
failed / skipped / missed）、中文原因、关联运行 run_id 与收尾时间。

同时建三个索引：
- `ix_schedule_fires_schedule_id_fire_at`：(schedule_id, fire_at DESC)，页签按时间倒序分页读；
- `uq_schedule_fires_cron_slot`：(schedule_id, fire_at) WHERE trigger = 'cron' 的部分唯一索引，
  做**跨进程去重**：本地与服务器共用库时两个进程会在同一分钟各触发一次，第二个插入靠
  ON CONFLICT DO NOTHING 放弃，只有一条记录、只建一个运行。manual 不在索引里（连点两次就该跑两次）；
- `ix_schedule_fires_created_at`：保留期清理按 created_at 分批删，没有它每批都要全表扫。

为什么
------
此前跳过（任务不存在 / 已停用 / 没有创建者）与错过触发只打服务端日志，页面上完全看不见；
多进程共用库时的重复触发也没有数据库层的兜底。

影响
----
- 纯新增表，不改任何现有表与数据。
- 随 scheduled_jobs 删除级联清空；run_id 随运行删除置空（ON DELETE SET NULL）。

执行后必做
---------
重启后端（代码与表要同时到位；模型声明在 app/db/models.py 的 ScheduleFire）。

幂等
----
- 建表前查 to_regclass，已存在则跳过；DDL 同时带 IF NOT EXISTS。
- 离线模式（--sql）没有连接，查不了系统表：跳过探测直接输出 DDL，供 review 用。

执行：cd backend && ENV_FILE=.env.local .venv/bin/alembic upgrade head
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision id 必须 ≤32 字符：alembic_version.version_num 是 VARCHAR(32)
revision: str = "20261206_235000_schedule_fires"
# 先串在节点尝试次数迁移之后（主导提交时按实际顺序核对）
down_revision: Union[str, Sequence[str], None] = "20261206_230000_node_attempt"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "schedule_fires"


def _table_exists(bind, table: str) -> bool:
    return bind.execute(sa.text("SELECT to_regclass(current_schema() || '.' || :t)"), {"t": table}).scalar() is not None


def upgrade() -> None:
    # 表已存在（手工建过 / 重复执行）时只跳过建表；三个索引各自 IF NOT EXISTS，缺哪个补哪个
    if op.get_context().as_sql or not _table_exists(op.get_bind(), TABLE):
        _create_table()
    op.execute(
        f"CREATE INDEX IF NOT EXISTS ix_{TABLE}_schedule_id_fire_at "
        f"ON {TABLE} (schedule_id, fire_at DESC)"
    )
    op.execute(
        f"CREATE UNIQUE INDEX IF NOT EXISTS uq_{TABLE}_cron_slot "
        f"ON {TABLE} (schedule_id, fire_at) WHERE trigger = 'cron'"
    )
    op.execute(f"CREATE INDEX IF NOT EXISTS ix_{TABLE}_created_at ON {TABLE} (created_at)")


def _create_table() -> None:
    op.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {TABLE} (
            id BIGSERIAL PRIMARY KEY,
            schedule_id BIGINT NOT NULL REFERENCES scheduled_jobs(id) ON DELETE CASCADE,
            trigger VARCHAR(16) NOT NULL,
            fire_at TIMESTAMPTZ NOT NULL,
            status VARCHAR(16) NOT NULL,
            reason TEXT NULL,
            run_id BIGINT NULL REFERENCES runs(id) ON DELETE SET NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            finished_at TIMESTAMPTZ NULL
        )
        """
    )


def downgrade() -> None:
    """回退：删表会丢掉全部触发记录。它只是可观测性数据（排查窗口默认 30 天），无业务数据损失。"""
    if not op.get_context().as_sql and not _table_exists(op.get_bind(), TABLE):
        return
    op.execute(f"DROP TABLE IF EXISTS {TABLE}")
