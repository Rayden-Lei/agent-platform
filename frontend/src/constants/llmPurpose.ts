// 模型调用的用途代码 → 中文（调用日志页与运行详情「模型调用」共用）。代码由后端写入 llm_calls.purpose
export const LLM_PURPOSE_LABEL: Record<string, string> = {
  chat: '对话', workflow: '工作流', debug: '调试', summary: '摘要',
  rewrite: '检索改写', title: '会话标题', suggest: '追问建议', probe: '连通测试', embedding: '向量化',
}
