"""对话里工具结果的展示与持久化口径。

下发与落库分开：展示要小（控制 SSE 帧体积与页面渲染），落库要全（事后排查"接口到底返回了什么"）。

展示长度只有一个口径：配置项 settings.CHAT_TOOL_RESULT_MAX_CHARS（默认 1000，取值 100～8000，
上限就是这里的 TOOL_RESULT_STORE_CHARS）。智能体对话、模型对话、工作流对话的实时下发与历史消息接口的默认返回
都按它截断，同一条工具结果实时看到的与重开会话看到的一样长；历史消息接口带 full_tool_results 时给库里那份（≤ STORE）。
调试面板另放宽到 4000（chat_runner.DEBUG_TOOL_RESULT_CHARS）。
"""

# 落库（messages.tool_calls）的截断长度；历史接口默认按展示口径返回，只有排查时才取全量
TOOL_RESULT_STORE_CHARS = 8000
