import { batchAction, del, get, post, put, type Page, type PageQuery } from './core'
import type { ModelParams } from './models'

// ===== 智能体（docs/04 4.4）=====
// 发布语义（docs/15 3.2，FR-039）：这里读写的配置字段是草稿；对话、API Key、工作流只按 published_version 指向的线上快照回答，
// 保存不再立即生效，发布后才替换线上
export type AgentStatus = 'draft' | 'published' | 'offline' // 从未发布 / 线上可用 / 有线上版本但已下线
// 对话侧配置（docs/15 AG-06）：开场白（Markdown）与开场问题只在新会话首屏展示，不写进消息、不发给模型；没配是空串与空数组。
// allow_attachments：登录用户能否在对话里上传文件（docs/15 CH-13），默认关。
// history_messages / max_tool_iterations：带几条历史、一轮最多调几次工具（docs/15 AG-08），null = 跟随全局。
// suggested_questions：回答后要不要给追问建议（docs/15 CH-16），默认关
export interface AgentChatConfig {
  opening_statement: string
  starter_questions: string[]
  allow_attachments: boolean
  history_messages: number | null
  max_tool_iterations: number | null
  suggested_questions: boolean
}
export interface AgentRow {
  id: number
  name: string
  description: string | null
  system_prompt: string
  model_id: number
  params: ModelParams // 覆盖模型的 default_params，留空的键继承
  kb_ids: number[]
  tool_ids: number[]
  skill_ids: number[]
  status: AgentStatus | string
  version: number // 最近一次生成的版本号
  published_version: number | null // 线上版本号；从未发布为 null
  published_at: string | null
  has_unpublished_changes: boolean // 草稿与线上快照不同（计算值）
  // Prompt 模板绑定：绑定时 system_prompt 是渲染结果；outdated = 模板当前版本高于绑定时版本
  prompt_template_id: number | null
  prompt_template_version: number | null
  prompt_variables: Record<string, string>
  prompt_template_outdated: boolean
  chat_config: AgentChatConfig
  // 列表附带的关联信息
  model_name: string | null
  prompt_template_name: string | null
  created_by: number | null
  created_by_username: string | null
  created_at: string | null
  updated_at: string | null
  runs_7d: number // 不计装配页调试
  last_run_at: string | null
}
// system_prompt 与 prompt_template_id 二选一：绑定模板时 system_prompt 传空串，由后端渲染
export interface AgentInput {
  name: string
  description?: string
  system_prompt?: string
  model_id: number
  params?: ModelParams
  kb_ids?: number[]
  tool_ids?: number[]
  skill_ids?: number[]
  prompt_template_id?: number | null
  prompt_variables?: Record<string, string>
  chat_config?: AgentChatConfig // PUT 是整体覆盖，不传等于清空
}
// 更新草稿要带读到的 updated_at（乐观锁）：与库中不一致 409「已被他人修改」，防止两个人同时编辑互相覆盖
export interface AgentUpdateInput extends AgentInput { expected_updated_at: string }
// 技能引用：name 是模型调 load_skill 时传的标识，display_name 只用于展示
export interface AgentSkillRef { id: number; name: string; display_name: string; always_on: boolean; is_enabled: boolean }
export interface AgentDetail extends AgentRow {
  model: { id: number; name: string; provider: string; model_name: string; is_enabled: boolean } | null
  tools: { id: number; name: string; type: string; is_enabled: boolean }[]
  missing_tool_ids: number[]
  knowledge_bases: { id: number; name: string; is_public: boolean }[]
  missing_kb_ids: number[]
  skills: AgentSkillRef[]
  missing_skill_ids: number[]
  prompt_template: { id: number; name: string; version: number; variables: { name: string; description?: string; required?: boolean; default?: string | null }[] } | null
  // 草稿与线上两份同形快照（字段由后端 snapshot_of 定义）：发布弹窗与版本对比据此做字段级差异；从未发布时线上为 null
  draft_snapshot: AgentSnapshot
  live_snapshot: AgentSnapshot | null
}
export type AgentSnapshot = Record<string, unknown>
// 发布 / 回滚上线的结果：published 生成了新线上版本或重新上线；unchanged 与线上一致，什么都没做
export interface AgentPublishResult extends AgentRow { publish_result: 'published' | 'unchanged' }
// 可对话智能体的对外资料（GET /agents/available）：任何登录角色都能取，只含这几个字段；除发布时间外都取线上快照
export interface AgentBrief {
  id: number
  name: string
  description: string | null
  opening_statement: string | null
  starter_questions: string[]
  allow_attachments: boolean // 对话里能否上传文件（docs/15 CH-13）
  suggested_questions: boolean // 答完后能否再要几个追问建议（docs/15 CH-16）
  published_at: string | null
}
export interface AgentVersionRow {
  id: number
  version: number
  snapshot: AgentSnapshot // 已补齐成与草稿快照同形
  created_at: string
  created_by: number | null
  created_by_username: string | null
  note: string | null // 发布说明；迁移补发的是"迁移补发"，回滚上线的是"回滚到 vN"
  is_live: boolean
  model_name: string | null
  prompt_template_name: string | null
}

export const listAgents = (params?: PageQuery) => get<Page<AgentRow>>('/agents', params)
export const listAvailableAgents = (params?: PageQuery) => get<Page<AgentBrief>>('/agents/available', params)
// 单个可对话智能体：未发布或已下线 403、不存在 404；深链与超过一页时定位当前智能体
export const getAvailableAgent = (id: number) => get<AgentBrief>(`/agents/available/${id}`)
// 用户反馈（docs/15 CH-09）：管理面按智能体列出赞 / 踩，含回答摘要与评价人
export interface AgentFeedbackRow {
  id: number
  message_id: number
  conversation_id: number
  rating: 'like' | 'dislike'
  reasons: string[]
  comment: string | null
  answer_excerpt: string | null
  content_hidden: boolean // 不是自己创建的智能体：回答摘要与补充说明为 null（docs/15 D-14）
  rater: string
  created_at: string
}
export const listAgentFeedbacks = (id: number, params?: PageQuery) => get<Page<AgentFeedbackRow>>(`/agents/${id}/feedbacks`, params)
export const getAgent = (id: number) => get<AgentDetail>(`/agents/${id}`)
export const createAgent = (data: AgentInput) => post<AgentRow>('/agents', data)
export const updateAgent = (id: number, data: AgentUpdateInput) => put<AgentRow>(`/agents/${id}`, data)
export const deleteAgent = (id: number) => del(`/agents/${id}`)
export const publishAgent = (id: number, note?: string) => post<AgentPublishResult>(`/agents/${id}/publish`, note ? { note } : undefined)
export const offlineAgent = (id: number) => post<{ id: number; status: AgentStatus }>(`/agents/${id}/offline`)
export const batchAgents = (ids: number[], action: 'publish' | 'offline' | 'delete') => batchAction('/agents', ids, action)
export const getAgentVersions = (id: number, params?: PageQuery) => get<Page<AgentVersionRow>>(`/agents/${id}/versions`, params)
// 恢复到草稿：草稿 = 该版本快照，线上不变
export const restoreAgentVersion = (id: number, versionId: number) => post<AgentRow>(`/agents/${id}/versions/${versionId}/restore`)
// 回滚上线：用该版本快照生成新版本并立即上线，草稿不动
export const rollbackAgent = (id: number, versionId: number) => post<AgentPublishResult>(`/agents/${id}/rollback/${versionId}`)
// 复制智能体（AG-13）：只复制草稿配置，副本是草稿态、名称加"副本"；返回体与新建一致
export const duplicateAgent = (id: number) => post<AgentRow>(`/agents/${id}/duplicate`)
