import { get, type PageQuery } from './core'
import type { RunRow } from './runs'
import type { DegradedItem, SchedulerStatus } from './system'

// ===== 运营统计（docs/04 4.17）：数据库侧聚合，按 REPORT_TIMEZONE 切天 =====
// 各聚合接口共用的指标块；avg_latency_ms 只算已结束的运行，success_rate 分母为 0 时 null
export interface RunMetrics {
  total: number
  success: number
  failed: number
  cancelled: number
  awaiting_review: number
  running: number
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
  cost: number
  avg_latency_ms: number | null
  success_rate: number | null
}
export interface DailyRunStat extends RunMetrics { date: string }
export interface StatsOverview {
  resources: Record<'agents' | 'published_agents' | 'models' | 'enabled_models' | 'workflows' | 'knowledge_bases' | 'documents' | 'tools' | 'prompt_templates' | 'users' | 'api_keys' | 'schedules', number>
  today: RunMetrics
  last_7d: RunMetrics
  pending: Record<'awaiting_review' | 'running' | 'stuck_running' | 'failed_today' | 'failed_documents' | 'processing_documents' | 'open_breakers' | 'unregistered_schedules', number>
  degraded: DegradedItem[]
  scheduler: SchedulerStatus
  recent_runs: RunRow[]
}
export interface ModelUsageRow extends RunMetrics {
  model_id: number
  name: string
  provider: string
  model_name: string
  is_enabled: boolean
  agents_count: number
  breaker: { state: string; consecutive_failures: number; retry_after_seconds: number } | null
}
export interface AgentUsageRow extends RunMetrics {
  agent_id: number
  name: string
  status: string
  model_id: number | null
  model_name: string | null
  conversations: number
  messages: number
  last_run_at: string | null
}
export interface WorkflowUsageRow extends RunMetrics {
  workflow_id: number
  name: string
  status: string
  last_run_at: string | null
}
// 智能体运营分析（docs/15 OP-07）：使用者按 (user_id, channel, api_key_id, end_user, share_id) 组合去重
export interface AgentEngagement {
  agent_id: number
  days: number
  timezone: string
  active_users: number
  new_users: number
  conversations: number
  avg_turns: number | null
  satisfaction: number | null
  likes: number
  dislikes: number
  avg_first_token_ms: number | null
  p95_first_token_ms: number | null
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
  total_cost: number
  by_channel: { source: string; total: number; success: number }[]
}

export const getStatsOverview = () => get<StatsOverview>('/stats/overview')
export const getDailyRunStats = (params?: PageQuery) => get<{ days: number; timezone: string; items: DailyRunStat[] }>('/stats/runs/daily', params)
// 保留未调用：时间窗内的汇总指标。与它同口径的数已经能拿到 —— 智能体 / 工作流统计页签用
// getAgentUsage / getWorkflowUsage 的 items[0]（同一份 RunMetrics，还多带会话数、最近运行时间），
// 运行记录页用 getRunsSummary（随列表筛选联动、多给耗时分位与延迟分布）。再接一条只会多一份重复来源。
export const getPeriodSummary = (params?: PageQuery) => get<RunMetrics & { days: number }>('/stats/runs/summary', params)
// 按 Key 的用量（docs/15 PB-13）：时间窗汇总 + 按天趋势；developer 看别人的 Key 返回 404
export interface ApiKeyUsage { api_key_id: number; days: number; timezone: string; summary: RunMetrics; items: DailyRunStat[] }
export const getApiKeyUsage = (keyId: number, days: number) => get<ApiKeyUsage>(`/stats/api-keys/${keyId}`, { days })
export const getModelUsage = (params?: PageQuery) => get<{ days: number; items: ModelUsageRow[] }>('/stats/models', params)
export const getAgentUsage = (params?: PageQuery) => get<{ days: number; items: AgentUsageRow[] }>('/stats/agents', params)
// 智能体运营分析（docs/15 OP-07）：活跃 / 新增用户、会话轮数、满意度、首字耗时与来源拆分
export const getAgentEngagement = (agentId: number, days: number) => get<AgentEngagement>(`/stats/agents/${agentId}/engagement`, { days })
export const getWorkflowUsage = (params?: PageQuery) => get<{ days: number; items: WorkflowUsageRow[] }>('/stats/workflows', params)
// 按工具的用量（docs/15 RS-09）：测试与调试不计入；窗口内没有调用的工具不在 items 里
export interface ToolUsageRow {
  tool_id: number; tool_name: string; calls: number; failed: number; denied: number; success_rate: number
  avg_duration_ms: number; p95_duration_ms: number; last_called_at: string
}
export const getToolUsage = (params?: PageQuery) => get<{ days: number; items: ToolUsageRow[] }>('/stats/tools', params)
