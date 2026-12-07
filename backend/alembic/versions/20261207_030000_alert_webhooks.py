"""alert_webhooks：群机器人 webhook 配置（docs/15 OP-11，D-42 选 B）。

改什么
------
新增一张表 `alert_webhooks`：飞书 / 钉钉 / 企业微信 / 通用群机器人的推送地址与可选签名密钥、
最低推送级别、启停与最近一次发送结果。名称唯一（`uq_alert_webhooks_name`）。

为什么
------
站内告警前半（2026-12-07）只有铃铛；运维希望告警同时推到群里。钉钉的 access_token、
企业微信的 key 都在 webhook URL 里，URL 本身就是凭据，因此与签名密钥一样加密落库，
接口只回 `scheme://host/…末4位` 的掩码。

影响
----
- 纯新增表，不改任何现有表与数据；告警推送是旁路，发送失败不影响原事件流程。
- 全平台最多 10 条由服务层计数（产品口径，不是库约束）。

执行后必做
----------
重启后端（代码与表同时到位；模型声明在 app/db/models.py 的 AlertWebhook）。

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
revision: str = "20261207_030000_alert_webhooks"
# 串在告警表之后，保持单 head
down_revision: Union[str, Sequence[str], None] = "20261206_220000_model_caps"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "alert_webhooks"


def _table_exists(bind, table: str) -> bool:
    return bind.execute(sa.text("SELECT to_regclass(current_schema() || '.' || :t)"), {"t": table}).scalar() is not None


def upgrade() -> None:
    if op.get_context().as_sql or not _table_exists(op.get_bind(), TABLE):
        _create_table()


def _create_table() -> None:
    op.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {TABLE} (
            id BIGSERIAL PRIMARY KEY,
            name VARCHAR(64) NOT NULL,
            kind VARCHAR(16) NOT NULL,
            url_enc TEXT NOT NULL,
            secret_enc TEXT NULL,
            min_severity VARCHAR(16) NOT NULL DEFAULT 'warning',
            is_enabled BOOLEAN NOT NULL DEFAULT true,
            last_sent_at TIMESTAMPTZ NULL,
            last_status VARCHAR(16) NULL,
            last_error VARCHAR(500) NULL,
            created_by BIGINT NULL REFERENCES users(id) ON DELETE SET NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT uq_{TABLE}_name UNIQUE (name)
        )
        """
    )


def downgrade() -> None:
    """回退：群机器人只是通知配置，删表不损失业务数据；离线模式与 upgrade 对称。"""
    if op.get_context().as_sql or _table_exists(op.get_bind(), TABLE):
        op.execute(f"DROP TABLE IF EXISTS {TABLE}")
