import { batchAction, del, get, post, put, type Page, type PageQuery } from './core'
import type { ModelCapability } from '../constants/modelCapabilities'

// ===== 模型（docs/04 4.3）=====
// 模型调用参数：模型的 default_params 与智能体的 params 同一结构（后端 schemas.ModelParams，只认这四个键，未知键 422）。
// 运行时按"模型默认 ← 智能体覆盖"合并，留空的键继承上一层
export interface ModelParams {
  temperature?: number | null
  top_p?: number | null
  max_tokens?: number | null
  thinking?: 'disabled' | 'enabled' | null
}
// 提交前去掉留空的键：留空表示继承 / 不设置，不能把 null 当显式值发给后端
export const compactParams = (params?: ModelParams | null): ModelParams =>
  Object.fromEntries(Object.entries(params || {}).filter(([, v]) => v !== undefined && v !== null && v !== '')) as ModelParams

export interface ModelRow {
  id: number
  name: string
  provider: string
  api_base: string
  model_name: string
  default_params: ModelParams
  capabilities: ModelCapability[]
  context_window: number | null
  // 备用模型（docs/15 RS-03）：智能体回答时本模型不可用、且还没开始回答，就切到它一次
  fallback_model_id: number | null
  fallback_model_name: string | null
  is_enabled: boolean
  price_input: number | null
  price_output: number | null
  agents_count: number
  created_by: number | null
  created_by_username: string | null
  created_at: string | null
  updated_at: string | null
}
export interface ModelInput {
  name: string
  provider: string
  api_base: string
  api_key?: string // 编辑时留空表示沿用已有密钥
  model_name: string
  default_params?: ModelParams
  capabilities?: ModelCapability[]
  context_window?: number | null
  fallback_model_id?: number | null // 整体覆盖：不传等于清空
  price_input?: number | null
  price_output?: number | null
}
export interface ModelDetail extends ModelRow { agents: { id: number; name: string; status: string }[] }

// 系统默认模型（docs/15 RS-02）：存的模型被删除 / 停用时后端对应项返回 null
export interface ModelRef { id: number; name: string }
export interface ModelDefaults {
  default_chat_model: ModelRef | null
  system_task_model: ModelRef | null
}
export interface ModelDefaultsInput {
  default_chat_model_id: number | null
  system_task_model_id: number | null
}

export const listModels = (params?: PageQuery) => get<Page<ModelRow>>('/models', params)
export const getModel = (id: number) => get<ModelDetail>(`/models/${id}`)
export const createModel = (data: ModelInput) => post<ModelRow>('/models', data)
export const updateModel = (id: number, data: ModelInput) => put<ModelRow>(`/models/${id}`, data)
export const deleteModel = (id: number) => del(`/models/${id}`)
export const toggleModel = (id: number) => post<{ id: number; is_enabled: boolean }>(`/models/${id}/toggle`)
export const batchModels = (ids: number[], action: 'enable' | 'disable' | 'delete') => batchAction('/models', ids, action)
export const getModelDefaults = () => get<ModelDefaults>('/models/defaults')
export const updateModelDefaults = (data: ModelDefaultsInput) => put<ModelDefaults>('/models/defaults', data)
// 连通测试：成功会关闭该模型的熔断（人工恢复手段）；失败不抛错，data.ok=false 带 error。
// latency_ms 是整次耗时，ttft_ms 是首 token 耗时（上游不支持流式时为 null）
export const testModel = (id: number) => post<{ code: number; message: string; data: { ok: boolean; reply?: string; error?: string; latency_ms: number; ttft_ms: number | null } }>(`/models/${id}/test`)
