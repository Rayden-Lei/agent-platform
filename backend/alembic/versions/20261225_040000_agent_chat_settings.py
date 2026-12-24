"""agent_chat_set：对话设置加历史条数与工具轮数，时间与计算器登记成工具行并补绑给存量智能体（docs/15 AG-08，FR-055，D-21 选 A）。

改什么
------
1. `tools` 补 `current_time`、`calculator` 两行（type=builtin），已有同名行的不动。
2. `agents.chat_config` 与 `agent_versions.snapshot.chat_config` 补 `history_messages`、`max_tool_iterations` 两个键，值为 null（跟随全局）。
3. 同一批行的 `tool_ids` 追加上面两个工具的 id，已经绑了的不重复加。

为什么
------
时间与计算器此前写死在代码里，每个智能体无条件挂上：工具页停用不掉，不需要它们的智能体也要多带两份工具声明
（docs/09 第 4 节实测首字节从 3.6～5.3 秒升到 5.5～11.7 秒）。改成和其他工具一样按 tool_ids 绑定后，
存量智能体补绑才能保持原来的行为；新建的默认不绑。

影响
----
草稿与每个版本的快照都改，所以不会冒出"未发布修改"，回滚到旧版本也照旧带这两个工具；不动 updated_at。
工作流里原来没绑任何工具的智能体节点，之后会和对话一样带上这两个工具。
旧代码遇到绑定的这两行会打一条"未知的内置工具名"告警并跳过（它自己恒带），行为不变，**先迁移再部署**即可。

幂等
----
"chat_config 里有没有 history_messages 键"就是这一行处理过没有的标记，键与绑定在同一条 UPDATE 里写，
重跑时已处理的行（包括使用者后来自己解绑的）不会再被补绑。

执行：cd backend && ENV_FILE=.env.local .venv/bin/alembic upgrade head
"""
from typing import Sequence, Union

from alembic import op

# revision id 必须 ≤32 字符：alembic_version.version_num 是 VARCHAR(32)
revision: str = "20261225_040000_agent_chat_set"
down_revision: Union[str, Sequence[str], None] = "20261225_030000_fallback_model"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# 说明文字与 app/tools/builtin.py 一致；迁移不导入应用代码，免得以后改目录时旧迁移跟着变
BUILTINS = {
    "current_time": "获取当前日期和时间。",
    "calculator": "计算数学表达式，仅支持数字与 + - * / ** 运算。参数 expression 为算式字符串，如 \"(2+3)*4\"。",
}
NAMES = ", ".join(f"'{name}'" for name in BUILTINS)
NEW_KEYS = """'{"history_messages": null, "max_tool_iterations": null}'::jsonb"""


def _appended(tool_ids: str) -> str:
    """原来的 tool_ids 后面接上还没绑的内置工具 id（按名字顺序，结果确定）。"""
    return (f"{tool_ids} || COALESCE((SELECT jsonb_agg(t.id ORDER BY t.name) FROM tools t "
            f"WHERE t.type = 'builtin' AND t.name IN ({NAMES}) AND NOT {tool_ids} @> to_jsonb(t.id)), '[]'::jsonb)")


def upgrade() -> None:
    op.execute("SET lock_timeout = '5s'")  # 拿不到锁就报错退出，不让后到的读写堵在它后面
    for name, description in BUILTINS.items():
        op.execute(
            "INSERT INTO tools (name, description, type, config, timeout, is_enabled, auth) "
            f"VALUES ('{name}', '{description}', 'builtin', '{{}}'::jsonb, 30, true, '{{}}'::jsonb) ON CONFLICT (name) DO NOTHING")
    draft_tools = "COALESCE(tool_ids, '[]'::jsonb)"
    op.execute(f"UPDATE agents SET tool_ids = {_appended(draft_tools)}, chat_config = chat_config || {NEW_KEYS} "
               "WHERE NOT chat_config ? 'history_messages'")
    snap_tools = "COALESCE(snapshot->'tool_ids', '[]'::jsonb)"
    snap_chat = "COALESCE(snapshot->'chat_config', '{}'::jsonb)"
    op.execute(
        f"UPDATE agent_versions SET snapshot = snapshot || jsonb_build_object('tool_ids', {_appended(snap_tools)}, "
        f"'chat_config', {snap_chat} || {NEW_KEYS}) WHERE NOT {snap_chat} ? 'history_messages'")


def downgrade() -> None:
    """回退：去掉两个键（已设的历史条数与轮数会丢）。工具行与绑定留着 —— 旧代码会跳过它们、自己恒带这两个工具，
    而且分不清哪些是本次补绑的、哪些是使用者自己绑的。"""
    op.execute("SET lock_timeout = '5s'")
    op.execute("UPDATE agents SET chat_config = chat_config - 'history_messages' - 'max_tool_iterations'")
    op.execute("UPDATE agent_versions SET snapshot = jsonb_set(snapshot, '{chat_config}', "
               "(snapshot->'chat_config') - 'history_messages' - 'max_tool_iterations') WHERE snapshot ? 'chat_config'")
