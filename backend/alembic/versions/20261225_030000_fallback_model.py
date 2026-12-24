"""fallback_model：模型可以指定一个备用模型，运行记录记下"从哪个模型切过来"（docs/15 RS-03，FR-086，D-37 选 A）。

改什么
------
`models` 加 `fallback_model_id`（可空，外键 models，删除被指向的模型时置空）与检查约束"不能指向自己"；
`runs` 加 `fallback_from_model_id`（可空，外键 models，删除模型时置空）。

为什么
------
对外开放之后，上游一抖动（连接失败、超时、限流、5xx、熔断中），调用方直接看到 503。给模型配一个备用，
在回答的第一个字出来之前失败时切过去一次；运行记录的 model_id 记实际回答用的模型，成本才不会归错，
fallback_from_model_id 记原本该用的那个，方便查"为什么这条是另一个模型答的"。

影响
----
只加可空列，PG 只改元数据；存量行为 NULL，即"没配备用 / 没切换过"。旧代码不读写这两列。
外键在 runs 上建索引：删模型时要按它找引用行。

执行后必做
----------
重启后端（模型声明在 app/db/models.py 的 ModelConfig / Run）。**先迁移再部署新代码**。

幂等
----
加列带 IF NOT EXISTS（外键随列一起加，列已存在就整句跳过）；检查约束先查 pg_constraint；离线模式（--sql）跳过探测直接输出。

执行：cd backend && ENV_FILE=.env.local .venv/bin/alembic upgrade head
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision id 必须 ≤32 字符：alembic_version.version_num 是 VARCHAR(32)
revision: str = "20261225_030000_fallback_model"
down_revision: Union[str, Sequence[str], None] = "20261225_020000_chat_attach"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CHECK_NAME = "ck_models_fallback_not_self"


def _constraint_exists(bind, name: str) -> bool:
    return bind.execute(sa.text("SELECT 1 FROM pg_constraint WHERE conname = :n AND connamespace = current_schema()::regnamespace"),
                        {"n": name}).scalar() is not None


def upgrade() -> None:
    op.execute("SET lock_timeout = '5s'")  # 拿不到锁就报错退出，不让后到的读写堵在它后面
    op.execute("ALTER TABLE models ADD COLUMN IF NOT EXISTS fallback_model_id BIGINT NULL REFERENCES models (id) ON DELETE SET NULL")
    if op.get_context().as_sql or not _constraint_exists(op.get_bind(), CHECK_NAME):
        op.execute(f"ALTER TABLE models ADD CONSTRAINT {CHECK_NAME} CHECK (fallback_model_id IS NULL OR fallback_model_id <> id)")
    op.execute("ALTER TABLE runs ADD COLUMN IF NOT EXISTS fallback_from_model_id BIGINT NULL REFERENCES models (id) ON DELETE SET NULL")
    op.execute("CREATE INDEX IF NOT EXISTS ix_runs_fallback_from_model_id ON runs (fallback_from_model_id) "
               "WHERE fallback_from_model_id IS NOT NULL")


def downgrade() -> None:
    """回退：丢掉备用模型的配置与"从哪个模型切过来"的记录，运行记录的 model_id（实际用的模型）不变。"""
    op.execute("SET lock_timeout = '5s'")
    op.execute("ALTER TABLE runs DROP COLUMN IF EXISTS fallback_from_model_id")
    op.execute(f"ALTER TABLE models DROP CONSTRAINT IF EXISTS {CHECK_NAME}")
    op.execute("ALTER TABLE models DROP COLUMN IF EXISTS fallback_model_id")
