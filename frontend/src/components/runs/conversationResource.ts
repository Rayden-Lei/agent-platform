import type { RunRow } from '../../api'
import type { ResourceType } from '../../constants/resources'

// 运行记录里的会话该跳去哪：对话页只能打开"本人在界面里的会话"，别人的、API Key 与分享访客的一律 404
// （归属判定见后端 conversation_service.owns），这些改去对话日志看。
export function conversationResource(run: Pick<RunRow, 'user_id' | 'source'>, currentUserId?: number): ResourceType {
  const mine = run.user_id === currentUserId && run.source !== 'api_key' && run.source !== 'share'
  return mine ? 'conversation' : 'conversation_log'
}
