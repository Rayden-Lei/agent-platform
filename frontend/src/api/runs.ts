import { batchAction, downloadFile, get, post, type Page, type PageQuery } from './core'
import type { WorkflowGraph } from './workflows'

// ===== 运行记录（docs/04 4.10）=====
export type RunStatus = 'running' | 'success' | 'failed' | 'cancelled' | 'awaiting_review'
export type RunSource = 'chat' | 'ui' | 'api_key' | 'schedule' | 'debug' | 'share'
export interface RunTokenUsage { prompt_tokens?: number; completion_tokens?: number; total_tokens?: number }
export interface RunRow {
  id: number
  run_type: 'chat' | 'workflow' | string
  agent_id: number | null
  agent_name: string | null
  workflow_id: number | null
  workflow_name: string | null
  user_id: number | null
  username: string | null
  model_id: number | null
  model_name: string | null
  // 非空 = 原本该用的模型当时不可用，这次由备用模型回答（model_id 是实际回答的那个，docs/15 RS-03）
  fallback_from_model_id: number | null
  fallback_from_model_name: string | null
  conversation_id: number | null
  source: RunSource // runs.source 列，2026-09-25 起必有值（此前从 input 推算、可能为空）
  schedule_id: number | null
  api_key_id: number | null // 经 API Key 触发时的 Key
  share_id: number | null // 分享访客的运行（source=share）所属的分享链接
  agent_version: number | null // 回答用的智能体线上版本；调试运行为空
  workflow_version: number | null // 本次执行的工作流线上版本；试跑与 2026-11-15 之前的运行不记录（为空）
  status: RunStatus | string
  stuck: boolean // 超过后端阈值（STUCK_RUN_MINUTES）仍在运行，可以标记失败
  error: string | null
  output: Record<string, unknown> | null
  content_hidden: boolean // 别人智能体的对话，当前账号不能看原文：输入输出为空（docs/15 D-14）
  latency_ms: number
  token_usage: RunTokenUsage
  cost: number | null // 收尾时的成本快照，改单价不追溯
  started_at: string | null
  finished_at: string | null
}
export interface RunNodeRow {
  id: number
  node_id: string
  node_title: string | null // 运行当时的节点名称；没起名字或 2026-12-25 之前的日志为空
  node_type: string
  status: string
  attempt: number // 第几次尝试：配了失败重试的节点每次尝试各一条日志，从 1 开始
  error: string | null
  input: string | null // 引擎写的 JSON 文本快照，超过 WORKFLOW_NODE_LOG_MAX_CHARS（默认 2 万字）截断
  output: string | null
  input_original_length: number | null // 非空 = 输入被截断过，值是原文长度
  output_original_length: number | null
  started_at: string | null
  finished_at: string | null
  duration_ms: number | null
}
export interface RunDetail extends RunRow { input: Record<string, unknown> | null; nodes: RunNodeRow[] }
export interface LatencyBucket { label: string; from_ms: number; to_ms: number | null; count: number }
// 运行汇总统计：随列表筛选联动；耗时指标只统计已结束的运行
export interface RunsSummary {
  total: number
  running: number
  success: number
  failed: number
  cancelled: number
  awaiting_review: number
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
  total_cost: number
  avg_latency_ms: number | null
  p50_latency_ms: number | null
  p95_latency_ms: number | null
  success_rate: number | null
  latency_buckets: LatencyBucket[]
}

export const listRuns = (params?: PageQuery) => get<Page<RunRow>>('/runs', params)
export const getRunsSummary = (params?: PageQuery) => get<RunsSummary>('/runs/summary', params)
export const getRun = (id: number) => get<RunDetail>(`/runs/${id}`)
// 工作流运行当时执行的那张图：试运行是当时的草稿，正式运行是当时的线上版本；没有对应的图（很早的运行）404
export const getRunGraph = (id: number) => get<WorkflowGraph>(`/runs/${id}/graph`)
// 处置（docs/15 OP-10）：取消运行中的、把卡住的标记失败、用原入参重跑工作流
export const cancelRun = (id: number) => post<{ run_id: number; status: string }>(`/runs/${id}/cancel`)
export const markRunFailed = (id: number) => post<{ id: number; status: string }>(`/runs/${id}/mark-failed`)
export const rerunRun = (id: number) => post<{ run_id: number; status: string }>(`/runs/${id}/rerun`)
export const batchRuns = (ids: number[], action: 'mark_failed' | 'cancel') => batchAction('/runs', ids, action)

// 服务端导出：按当前筛选导出完整 CSV（不分页）。文件名与后端 Content-Disposition 同格式，
// downloadFile 用本地生成的名字落盘（响应头里的名字浏览器也会读，但这里显式给一个可读的）。
export const exportRuns = (params?: PageQuery) => {
  const d = new Date()
  const pad = (n: number) => String(n).padStart(2, '0')
  const stamp = `${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}-${pad(d.getHours())}${pad(d.getMinutes())}${pad(d.getSeconds())}`
  return downloadFile('/runs/export', `runs-${stamp}.csv`, params)
}
