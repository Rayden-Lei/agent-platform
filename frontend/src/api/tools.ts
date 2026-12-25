import { batchAction, del, get, post, put, type Page, type PageQuery } from './core'

// ===== 工具（docs/04 4.7，含在线测试）=====
export type ToolPropertyType = 'string' | 'number' | 'integer' | 'boolean'
// 参数值放到请求的哪个位置（docs/15 RS-07）；不写时 GET 放查询参数、其他方法放请求体。whole_body 表示它就是整个请求体
export type ToolParamLocation = 'path' | 'query' | 'header' | 'body' | 'whole_body'
/** remote_name：对方接口里的原名，与参数名不同时才有（请求头常带连字符，做不了参数名） */
export interface ToolProperty { type: ToolPropertyType; description?: string; enum?: string[]; location?: ToolParamLocation; remote_name?: string }
// HTTP 工具参数声明（docs/03-数据库设计.md 4.2 的 JSON Schema 子集）；后端保存时校验并规范化
export interface ToolParameters { type: 'object'; properties: Record<string, ToolProperty>; required: string[] }
// 目标地址白名单（docs/16 P3a）：只写主机名，执行时按域名后缀匹配；不填表示过渡期放行但每次留日志
// 内置工具自己的配置项声明（后端 tools/tool_config.py 下发），工具页据此渲染表单。
// 配置属于工具而不属于系统：同一平台上的两个 web_search 可以指向不同的搜索服务。
export interface ToolConfigField {
  key: string
  label: string
  description: string
  kind: 'str' | 'int' | 'secret'
  min: number
  max: number
  step: number
  unit: string
  placeholder: string
  default: string | number
}
export interface ToolConfig {
  url?: string; method?: string; headers?: Record<string, string>
  parameters?: ToolParameters; allowed_hosts?: string[]
  /** 值要按 JSON 还原成数组 / 对象再发送的参数名：声明里只能写成文本 */
  degraded_params?: string[]
  config_fields?: ToolConfigField[]
  [key: string]: unknown
}
// 鉴权（docs/04 4.7，2026-09-29 起）：凭据加密托管、任何接口不回传，只告诉你配没配（has_secret）
export type ToolAuthType = 'none' | 'api_key' | 'bearer' | 'basic'
export interface ToolAuth { type: ToolAuthType; location?: 'header' | 'query' | null; name?: string | null }
export interface ToolRow {
  id: number
  name: string
  description: string
  // mcp（docs/17 §5）：从外部 MCP server 同步来的工具，地址与凭据在 mcp_servers 那一行上
  type: 'builtin' | 'http' | 'mcp'
  /** 仅 type='mcp'：所属服务器、远端工具原名、服务器显示名（服务器已删时为 null） */
  mcp_server_id: number | null
  remote_name: string | null
  mcp_server_name: string | null
  config: ToolConfig
  timeout: number
  is_enabled: boolean
  agents_count: number
  /** 分组，空表示未分组 */
  group_name: string | null
  auth: ToolAuth & { has_secret: boolean }
  created_by: number | null
  created_by_username: string | null
  updated_at: string | null
  /** 近 7 天调用数与其中没成功的次数（失败 + 被拦截），不计测试与调试；只有列表接口带 */
  calls_7d?: number
  calls_7d_failed?: number
}
// secret 不传 = 沿用已有凭据；clear_secret 为真清除
export type ToolInput = Pick<ToolRow, 'name' | 'description' | 'type' | 'config' | 'timeout' | 'group_name'> & { auth: ToolAuth; secret?: string; clear_secret?: boolean }
export interface ToolDetail extends ToolRow { agents: { id: number; name: string; status: string }[] }

export const listTools = (params?: PageQuery) => get<Page<ToolRow>>('/tools', params)
export const getTool = (id: number) => get<ToolDetail>(`/tools/${id}`)
export const createTool = (data: ToolInput) => post<ToolRow>('/tools', data)
export const updateTool = (id: number, data: ToolInput) => put<ToolRow>(`/tools/${id}`, data)
export const deleteTool = (id: number) => del(`/tools/${id}`)
export const toggleTool = (id: number) => post<{ id: number; is_enabled: boolean }>(`/tools/${id}/toggle`)
export const batchTools = (ids: number[], action: 'enable' | 'disable' | 'delete') => batchAction('/tools', ids, action)
export interface ToolGroup { name: string; count: number }
export const listToolGroups = () => get<ToolGroup[]>('/tools/groups')

// 导入接口文档（docs/15 RS-07）：预览不写库；导入时后端重新解析文档，只认"选了哪几个、叫什么名字"。
// error 非空的接口导入不了（表单、上传文件等）；name_taken 表示默认名字已被别的工具占用
export interface OpenApiOperation {
  key: string
  method: string
  path: string
  name: string
  description: string
  tags: string[]
  server: string | null
  parameters: ToolParameters
  degraded_params: string[]
  notes: string[]
  error: string | null
  name_taken: boolean
}
export interface OpenApiPreview {
  title: string
  version: string
  /** 文档没写完整的服务地址时为空，由使用者补 */
  base_url: string
  auth: ToolAuth
  notes: string[]
  operations: OpenApiOperation[]
}
export interface OpenApiImportInput {
  content: string
  base_url: string
  group_name: string | null
  auth: ToolAuth
  secret?: string
  timeout: number
  items: { key: string; name: string }[]
}
export interface OpenApiImportResult {
  created: { key: string; id: number; name: string }[]
  failed: { key: string; name: string; detail: string }[]
}
export const OPENAPI_MAX_BYTES = 1024 * 1024
/** 一次最多导入多少个（后端 BATCH_MAX_IDS） */
export const OPENAPI_MAX_ITEMS = 100
export const previewOpenApi = (content: string) => post<OpenApiPreview>('/tools/import/openapi/preview', { content })
export const importOpenApi = (data: OpenApiImportInput) => post<OpenApiImportResult>('/tools/import/openapi', data)
// 工具调用记录（docs/15 RS-09）：参数、结果、错误各截到约 2000 字且已打码。
// content_hidden 为真表示没有权限看这次对话的内容（D-14），此时三项都是 null
export interface ToolCallRow {
  id: number
  tool_id: number | null
  tool_name: string
  source: 'chat' | 'api_key' | 'share' | 'debug' | 'workflow' | 'schedule' | 'admin_test'
  run_id: number | null
  agent_id: number | null
  status: 'success' | 'failed' | 'denied'
  arguments: string | null
  result: string | null
  error: string | null
  duration_ms: number
  started_at: string
  content_hidden: boolean
}
export const listToolCalls = (params?: PageQuery) => get<Page<ToolCallRow>>('/tool-calls', params)
// HTTP 工具的 args 先按参数声明校验，不合法 400 "参数校验失败：..." 且不发起调用
export const testTool = (id: number, data: { args: Record<string, unknown> }) => post<{ code: number; message: string; data: { result: unknown } }>(`/tools/${id}/test`, data)
