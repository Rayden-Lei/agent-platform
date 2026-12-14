import type { ConversationRow } from '../../api'

// 会话 → 它所在的对话页地址。会话深链解析（Chat.tsx）与手机导航抽屉的"最近对话"共用这一份映射，
// 新增对话类型时只改这里。工作流会话没有独立的会话视图，落到该工作流的运行页。
// 归属对象已删除（target_id 为空）时返回 null，由调用方决定落到哪里。
export function conversationPath(conv: Pick<ConversationRow, 'id' | 'kind' | 'target_id'>): string | null {
  if (!conv.target_id) return null
  if (conv.kind === 'agent') return `/agents/${conv.target_id}/chat?conversation=${conv.id}`
  if (conv.kind === 'workflow') return `/workflows/${conv.target_id}/run`
  return `/chat?model=${conv.target_id}&conversation=${conv.id}`
}
