import { get, post, type Page, type PageQuery } from './core'

// ===== 站内告警（docs/15 OP-11）=====
// 管理端顶栏通知铃铛读这里：列表 / 未读数 / 标已读。告警没有归属人（admin / developer 共用一张列表），
// is_read 是"当前登录用户"的已读状态，服务端按用户计算。
export interface AlertRow {
  id: number
  rule: string
  severity: 'error' | 'warning' | 'info'
  title: string
  detail: string | null
  link: string | null     // 站内跳转路径（模型 / 定时任务 / 文档 / API Key）
  occurrences: number     // 累计发生次数（静默期内合并到同一条）
  first_at: string | null
  last_at: string | null
  is_read: boolean
}

export type AlertSeverity = AlertRow['severity']

export const listAlerts = (params?: PageQuery) => get<Page<AlertRow>>('/alerts', params)
export const getAlertUnreadCount = () => get<{ count: number }>('/alerts/unread-count')
export const markAlertRead = (id: number) => post(`/alerts/${id}/read`)
export const markAllAlertsRead = () => post('/alerts/read-all')
