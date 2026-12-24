import type { ConversationRow, MessageRow } from './chat'
import { get, type Page, type PageQuery } from './core'

// ===== 对话日志审阅（docs/04 4.6b）=====
// 管理面查看**全部**会话，含 API Key 与分享访客发起的；仅 admin / developer。
// 与 chat.ts 的 /conversations 分工：那边只有"当前登录人自己的会话"，这里不看归属。
export type ConversationChannel = 'ui' | 'api' | 'share'

export interface ConversationLogRow {
  id: number
  channel: ConversationChannel
  kind: ConversationRow['kind']
  target_id: number | null
  target_name: string | null
  title: string | null
  summary: string | null
  message_count: number
  // 界面会话是本人；API Key 与公开分享的会话是 Key 归属人 / 分享创建者，真正的提问者看 end_user
  user_id: number
  username: string | null
  api_key_id: number | null // Key 删除后为空，会话仍在
  api_key_name: string | null
  end_user: string | null // API 调用方传的终端用户标识，或公开分享的访客 id
  share_id: number | null
  created_at: string
  updated_at: string
}

export const listConversationLogs = (params?: PageQuery) => get<Page<ConversationLogRow>>('/conversation-logs', params)
// 查看他人会话会写一条审计（view / conversation），所以只在使用者点开时才取，不要预取或轮询
export const listConversationLogMessages = (id: number) => get<MessageRow[]>(`/conversation-logs/${id}/messages`)
