import { batchAction, del, downloadFile, get, post, put, type Page, type PageQuery } from './core'

// ===== 用户（docs/04 4.2）=====
export interface UserRow {
  id: number
  username: string
  role: string
  is_active: boolean
  must_change_password: boolean // 被重置或初始口令未改：下次登录必须先改密（docs/15 OP-04）
  created_at: string | null
  updated_at: string | null
}
export const listUsers = (params?: PageQuery) => get<Page<UserRow>>('/users', params)
export const createUser = (data: { username: string; password: string; role: string }) => post<UserRow>('/users', data)
export const updateUser = (id: number, data: { role?: string; is_active?: boolean }) => put<UserRow>(`/users/${id}`, data)
export const deleteUser = (id: number) => del(`/users/${id}`)
// 重置后该用户的旧令牌全部失效；must_change_password 为真时它下次登录只能先改密（默认真）
export const resetUserPassword = (id: number, password: string, mustChangePassword = true) =>
  post(`/users/${id}/reset-password`, { password, must_change_password: mustChangePassword })
export const batchUsers = (ids: number[], action: 'enable' | 'disable' | 'delete') => batchAction('/users', ids, action)

// 用户详情（docs/15 OP-13）：列表项字段 + 最近登录 + 近 30 天用量 + 名下资源
export interface UserDeleteBlocker {
  kind: string      // 清单里的标识（models / agents / runs…）
  label: string     // 中文名（模型 / 智能体 / 运行记录…）
  count: number
}
export interface UserDeleteImpact {
  can_delete: boolean   // 能不能删：没有阻断项、且不是自己
  is_self: boolean      // 是不是当前登录的账号（服务端也拦，400）
  blockers: UserDeleteBlocker[]
}
export interface UserRecentLogin {
  created_at: string
  ip: string | null
  success: boolean
}
export interface UserUsage30d {
  total: number
  success: number
  failed: number
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
  total_cost: number
  success_rate: number | null   // 没有可比较的样本时为 null（页面显示"-"）
}
export interface UserDetailRow extends UserRow {
  recent_logins: UserRecentLogin[]
  usage_30d: UserUsage30d
  resources: UserDeleteBlocker[]   // 只列 count>0 的（为 0 的页面显示"暂无"）
}
export const getUser = (id: number) => get<UserDetailRow>(`/users/${id}`)
// 删除前的影响预览：只读，不写审计
export const getUserDeleteImpact = (id: number) => get<UserDeleteImpact>(`/users/${id}/delete-impact`)

// ===== 审计日志（docs/04 4.11）=====
export interface AuditLogRow {
  id: number
  user_id: number | null
  username: string
  action: string
  resource: string
  resource_id: number | null
  detail: Record<string, unknown>
  ip: string | null
  created_at: string | null
}
export const listAuditLogs = (params?: PageQuery) => get<Page<AuditLogRow>>('/audit-logs', params)
// 服务端导出：按当前筛选导出完整 CSV（不分页），筛选与排序参数和列表完全一致。
// 文件名与后端 Content-Disposition 同格式，downloadFile 用本地生成的名字落盘。
export const exportAuditLogs = (params?: PageQuery) => {
  const d = new Date()
  const pad = (n: number) => String(n).padStart(2, '0')
  const stamp = `${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}-${pad(d.getHours())}${pad(d.getMinutes())}${pad(d.getSeconds())}`
  return downloadFile('/audit-logs/export', `audit-logs-${stamp}.csv`, params)
}

// ===== API Key（docs/04 4.12）：developer 只能看到、操作本人创建的（服务端按归属过滤，他人的一律 404）=====
export interface ApiKeyRow {
  id: number
  name: string
  key_prefix: string
  // null = 不限次数；0 = 一次都不许调（docs/15 PB-11）。此前 0 被当成"不限"，与后端恒 429 相反
  quota: number | null
  used: number
  is_enabled: boolean
  allowed_ips: string[]          // 来源白名单（IP 或 CIDR），空 = 不限制
  rate_limit_per_minute: number  // 每分钟限速，0 = 用服务端全局默认
  // 资源作用域（docs/15 3.7.1）：只能调这些智能体与工作流，检索除公开库外只放行这些库；三者都空的是迁移前建的、调不了任何资源
  agent_ids: number[]
  workflow_ids: number[]
  kb_ids: number[]
  scope: { agents: ApiKeyScopeItem[]; workflows: ApiKeyScopeItem[]; knowledge_bases: ApiKeyScopeItem[] }
  user_id: number
  username: string | null        // 创建人，admin 视角区分归属
  expires_at: string | null      // 有效期（带时区 ISO 8601）；null = 永不过期
  is_expired: boolean            // 是否已过期：服务端按 expires_at 算好下发，前端只展示、不自己判
  last_used_at: string | null
  created_at: string | null
}
// 作用域里的资源；name 为 null 表示资源已删除
export interface ApiKeyScopeItem { id: number; name: string | null }
export interface ApiKeyInput {
  name: string
  // null = 不限次数（显式 null 是有效取值，不是"未提供"）；0 = 一次都不许调
  quota: number | null
  // 有效期：null = 永不过期（更新时显式 null = 清除）；须带时区且是未来时间（服务端 422）
  expires_at: string | null
  allowed_ips: string[]
  rate_limit_per_minute: number
  agent_ids: number[]   // 三类作用域至少一个非空（服务端 400）
  workflow_ids: number[]
  kb_ids: number[]
  owner_user_id?: number // 代发给哪个用户（仅 admin，docs/15 D-15）；不传归属自己
}
export const listApiKeys = (params?: PageQuery) => get<Page<ApiKeyRow>>('/api-keys', params)
// API Key 创建时服务端会返回一次明文 key，之后不再可查（见 ApiKeys 页）
export const createApiKey = (data: ApiKeyInput) => post<ApiKeyRow & { key: string }>('/api-keys', data)
export const updateApiKey = (id: number, data: Partial<ApiKeyInput>) => put<ApiKeyRow>(`/api-keys/${id}`, data)
export const toggleApiKey = (id: number) => post<{ id: number; is_enabled: boolean }>(`/api-keys/${id}/toggle`)
// 轮换密钥（docs/15 PB-11）：原地换一把新明文，旧明文立即失效；名称、配额、作用域、白名单、限速与有效期不变，
// 累计用量（used）与创建时间保留。新明文只在此响应返回一次，之后无法找回
export const rotateApiKey = (id: number) => post<ApiKeyRow & { key: string }>(`/api-keys/${id}/rotate`)
export const deleteApiKey = (id: number) => del(`/api-keys/${id}`)
export const batchApiKeys = (ids: number[], action: 'enable' | 'disable' | 'delete') => batchAction('/api-keys', ids, action)

// ===== 定时任务（docs/04 4.13）=====
export interface ScheduleRow {
  id: number
  name: string
  workflow_id: number
  workflow_name: string | null
  cron: string
  cron_valid: boolean
  input: Record<string, unknown>
  is_enabled: boolean
  user_id: number | null
  username: string | null
  last_run_at: string | null
  last_run_id: number | null
  last_run_status: string | null
  next_run_at: string | null // 来自本进程调度器；停用或未注册为 null
  created_at: string | null
}
export interface ScheduleInput { name: string; workflow_id: number; cron: string; input: Record<string, unknown> }
// cron 预览（2026-12-06）：语法非法也是 200，valid=false + error；next_runs 为带时区偏移的 ISO 8601 串，
// timezone 是服务端解释 cron 用的时区（settings.SCHEDULE_TIMEZONE）
export interface CronPreview {
  valid: boolean
  error: string | null
  timezone: string
  next_runs: string[]
}
export const previewScheduleCron = (cron: string) => post<CronPreview>('/schedules/preview', { cron })
export const listSchedules = (params?: PageQuery) => get<Page<ScheduleRow>>('/schedules', params)
export const getSchedule = (id: number) => get<ScheduleRow>(`/schedules/${id}`)
export const createSchedule = (data: ScheduleInput) => post<ScheduleRow>('/schedules', data)
export const updateSchedule = (id: number, data: ScheduleInput) => put<ScheduleRow>(`/schedules/${id}`, data)
export const toggleSchedule = (id: number) => post<{ id: number; is_enabled: boolean }>(`/schedules/${id}/toggle`)
export const runScheduleNow = (id: number) => post<{ id: number; triggered_at: string }>(`/schedules/${id}/run`)
export const deleteSchedule = (id: number) => del(`/schedules/${id}`)
export const batchSchedules = (ids: number[], action: 'enable' | 'disable' | 'delete') => batchAction('/schedules', ids, action)

// 触发记录（docs/15 OP-12）：每次触发一条，成功 / 失败 / 跳过 / 错过都留痕；服务端按 fire_at 倒序分页
export interface ScheduleFireRow {
  id: number
  trigger: 'cron' | 'manual'  // cron 定时触发 / manual 立即执行
  fire_at: string             // cron 为应触发时刻截到分钟，manual 为点击时刻（带时区 ISO 8601）
  status: 'running' | 'succeeded' | 'failed' | 'skipped' | 'missed'
  reason: string | null       // 跳过与失败的中文原因
  run_id: number | null       // 关联运行（跳过与错过可能为空）
  created_at: string | null
  finished_at: string | null
}
export const listScheduleFires = (id: number, params?: PageQuery) =>
  get<Page<ScheduleFireRow>>(`/schedules/${id}/fires`, params)
