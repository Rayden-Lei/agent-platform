import { del, get, post, put, type Page, type PageQuery } from './core'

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

// ===== 群机器人 webhook（docs/15 OP-11，D-42 选 B）=====
// 告警同时推到飞书 / 钉钉 / 企业微信 / 通用群。地址与签名密钥都是凭据（钉钉 access_token、
// 企业微信 key 就在 URL 里），服务端只回 url_masked 与 has_secret，明文永远不出服务端。
export type AlertWebhookKind = 'feishu' | 'dingtalk' | 'wecom' | 'generic'
export type AlertWebhookStatus = 'ok' | 'failed' | 'skipped'

export interface AlertWebhookRow {
  id: number
  name: string
  kind: AlertWebhookKind
  url_masked: string
  has_secret: boolean
  min_severity: AlertSeverity
  is_enabled: boolean
  last_sent_at: string | null
  last_status: AlertWebhookStatus | null
  last_error: string | null
  created_at: string
  updated_at: string
}

export interface AlertWebhookInput {
  name: string
  kind: AlertWebhookKind
  url: string
  secret?: string | null
  min_severity: AlertSeverity
  is_enabled: boolean
}

// 更新：全部可选。url / secret 不传即保留；secret 传 '' 表示清除。
export type AlertWebhookUpdate = Partial<AlertWebhookInput>

export interface AlertWebhookTestResult {
  ok: boolean
  status_code: number | null
  error: string | null
}

export const listAlertWebhooks = (params?: PageQuery) => get<Page<AlertWebhookRow>>('/alert-webhooks', params)
export const createAlertWebhook = (data: AlertWebhookInput) => post<AlertWebhookRow>('/alert-webhooks', data)
export const updateAlertWebhook = (id: number, data: AlertWebhookUpdate) => put<AlertWebhookRow>(`/alert-webhooks/${id}`, data)
export const deleteAlertWebhook = (id: number) => del(`/alert-webhooks/${id}`)
export const testAlertWebhook = (id: number) => post<AlertWebhookTestResult>(`/alert-webhooks/${id}/test`)
