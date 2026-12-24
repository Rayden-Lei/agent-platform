"""chat_attachments：对话附件，只存解析出的文本，不存原文件（docs/15 CH-13，FR-063，D-26 选 A）。

改什么
------
新建表 `chat_attachments`：谁上传的（user_id）、挂在哪个会话的哪条用户消息上（conversation_id / message_id，
上传后、发送前两者为空）、文件名 / 类型 / 大小、解析出的文本与它的字数、是否因过长截断。
三个索引：按 message_id 取一批消息的附件；按 conversation_id 供删会话时级联；
按 (user_id, created_at) 找"上传了没发送"的（部分索引，只含未绑定的行）。

为什么
------
"上传文件再提问"需要在发送之前先把文件解析好；存解析文本而不是原文件，是 D-26 的决定：
存储与隐私面最小，满足"读完文件再答"。会话 / 消息 / 用户删除时随外键一起删除。

影响
----
只新增一张空表，不动存量数据；旧代码不认识这张表，照常运行。

执行后必做
----------
重启后端（模型声明在 app/db/models.py 的 ChatAttachment）。**先迁移再部署新代码**：
新代码读历史消息时会查这张表，表不存在就是 500。

幂等
----
建表与建索引都带 IF NOT EXISTS，可重复执行；支持离线模式（--sql）。

执行：cd backend && ENV_FILE=.env.local .venv/bin/alembic upgrade head
"""
from typing import Sequence, Union

from alembic import op

# revision id 必须 ≤32 字符：alembic_version.version_num 是 VARCHAR(32)
revision: str = "20261225_020000_chat_attach"
down_revision: Union[str, Sequence[str], None] = "20261225_010000_run_node"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("SET lock_timeout = '5s'")  # 外键要短暂锁住被引用的表，拿不到就报错退出，不堵后面的读写
    op.execute("""
        CREATE TABLE IF NOT EXISTS chat_attachments (
            id BIGSERIAL PRIMARY KEY,
            user_id BIGINT NOT NULL REFERENCES users (id) ON DELETE CASCADE,
            conversation_id BIGINT NULL REFERENCES conversations (id) ON DELETE CASCADE,
            message_id BIGINT NULL REFERENCES messages (id) ON DELETE CASCADE,
            name VARCHAR(255) NOT NULL,
            file_type VARCHAR(16) NOT NULL,
            size_bytes BIGINT NOT NULL,
            content TEXT NOT NULL,
            char_count INTEGER NOT NULL,
            truncated BOOLEAN NOT NULL DEFAULT false,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)
    # 删会话 / 用户时外键级联要按这两列找行；按消息取附件是每次打开会话都走的查询
    op.execute("CREATE INDEX IF NOT EXISTS ix_chat_attachments_message_id ON chat_attachments (message_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_chat_attachments_conversation_id ON chat_attachments (conversation_id)")
    # 未发送的附件：按上传人数未绑定的条数、按时间清理，都只看 message_id 为空的行
    op.execute("CREATE INDEX IF NOT EXISTS ix_chat_attachments_unbound ON chat_attachments (user_id, created_at) "
               "WHERE message_id IS NULL")


def downgrade() -> None:
    """回退：附件的解析文本随表一起丢失（原文件从未保存），对话消息本身不受影响。"""
    op.execute("SET lock_timeout = '5s'")
    op.execute("DROP TABLE IF EXISTS chat_attachments")
