import type { AgentInput } from './agents'
import client, { clearLoginAndRedirect } from './client'
import { batchAction, del, downloadFile, get, post, put, type Page, type PageQuery } from './core'
import type { ModelParams } from './models'
import type { PromptVariable } from './prompts'

// ===== 会话与消息（docs/04 4.6）=====
export interface ConversationRow {
  id: number
  // 会话归属的对话类型：三种类型的归属列互斥（agent_id / model_id / workflow_id），对外统一成 kind + target_id，
  // 页面据此决定左侧会话列表按哪个对象过滤、发送走哪个接口
  kind: 'model' | 'agent' | 'workflow'
  target_id: number | null // 归属对象（智能体 / 模型 / 工作流）的 ID
  target_name: string | null // 归属对象当时的名字；对象删除后仍保留，列表里不至于只剩一个数字
  title: string | null
  // 标题从哪来（docs/15 CH-20）：auto 首句截断 / model 首轮回答后由模型起的 / user 使用者改过。访客专用结构没有这一项
  title_source?: 'auto' | 'model' | 'user'
  summary: string | null // 更早消息的持久化摘要，用于排查模型"记错上下文"
  last_message_preview?: string | null // 最后一条消息的纯文本预览（列表行展示用，超长已由后端截断）
  // 置顶（列表接口新增，服务端已把置顶排在最前）。可选：分享访客页的会话是访客专用结构，
  // 没有置顶能力，前端据此合成 ConversationRow 时不带这两项。
  pinned?: boolean
  pinned_at?: string | null
  message_count: number
  created_at: string
  updated_at: string
}
export interface ChatTokenUsage { prompt_tokens?: number; completion_tokens?: number; total_tokens?: number }
export type FeedbackRating = 'like' | 'dislike'
// 助手回答的赞 / 踩（docs/15 CH-09）：reasons 是原因代码（见 constants/feedback.ts），comment 是补充说明
export interface MessageFeedback { rating: FeedbackRating; reasons: string[]; comment: string | null }
// 回答的结束状态（docs/15 CH-06）：complete 正常答完 / cancelled 被停止（正文是已生成的部分，可能为空）/
// failed 出错（正文是出错前已生成的部分，可能为空，error 是给使用者看的原因）。用户消息恒为 complete
export type MessageStatus = 'complete' | 'cancelled' | 'failed'
// 对话附件（docs/15 CH-13）：服务端只存解析出的文本，不存原文件，所以这里没有下载地址。
// char_count 是读到的字数；truncated 表示文件太长、只读了前面一部分
export interface ChatAttachment { id: number; name: string; file_type: string; size_bytes: number; char_count: number; truncated: boolean }
export interface AttachmentPolicy { extensions: string[]; max_mb: number; max_chars: number; max_count: number }
export interface MessageRow {
  id: number
  role: 'user' | 'assistant' | string
  content: string
  attachments: ChatAttachment[] // 这条消息带的文件（用户消息才有），只有文件信息
  tool_calls: unknown[]
  citations: unknown[]
  token_usage: ChatTokenUsage | null
  reasoning: string | null
  feedback?: MessageFeedback | null
  status: MessageStatus
  error: string | null
  suggested_questions: string[] // 这条回答的追问建议（docs/15 CH-16），没生成过也是空数组
  // 被重新生成 / 编辑替换掉的时间。对话页只拿到有效消息（恒为 null），管理面对话日志才会有非空的
  superseded_at: string | null
  created_at: string
}

export const listConversations = (params?: PageQuery) => get<Page<ConversationRow>>('/conversations', params)
export const getConversation = (id: number) => get<ConversationRow>(`/conversations/${id}`)
export const listMessages = (id: number) => get<MessageRow[]>(`/conversations/${id}/messages`)
export const deleteConversation = (id: number) => del(`/conversations/${id}`)
// 改标题 / 置顶（docs/15 CH-11）：两个字段至少给一个，返回结构同列表项
export const updateConversation = (id: number, data: { title?: string; pinned?: boolean }) =>
  put<ConversationRow>(`/conversations/${id}`, data)
// 批量删除：逐条独立执行，别人的 id 进 failed，不影响自己的
export const batchDeleteConversations = (ids: number[]) => batchAction('/conversations', ids, 'delete')
// 导出单个会话：文件名用会话标题（去掉路径分隔符），服务端响应头里另有同名的 RFC 5987 文件名
export const exportConversation = (id: number, format: 'markdown' | 'json', title?: string | null) => {
  const ext = format === 'json' ? 'json' : 'md'
  const name = (title || `conversation-${id}`).replace(/[\\/:*?"<>|]/g, '_')
  return downloadFile(`/conversations/${id}/export`, `${name}.${ext}`, { format })
}
// 回答反馈（docs/15 CH-09）：同一消息只有一条，重复提交是 upsert；DELETE 幂等
export const saveMessageFeedback = (conversationId: number, messageId: number, data: { rating: FeedbackRating; reasons: string[]; comment?: string | null }) =>
  put<MessageFeedback>(`/conversations/${conversationId}/messages/${messageId}/feedback`, data)
export const clearMessageFeedback = (conversationId: number, messageId: number) =>
  del(`/conversations/${conversationId}/messages/${messageId}/feedback`)
// 追问建议（docs/15 CH-16）：服务端要等模型几秒；signal 断开时服务端会一并取消那次模型调用
export const suggestQuestions = (conversationId: number, messageId: number, signal: AbortSignal) =>
  post<{ items: string[] }>(`/conversations/${conversationId}/messages/${messageId}/suggested-questions`, undefined, { signal })

// ===== 对话附件（docs/15 CH-13）：先上传拿 id，发消息时带 attachment_ids =====
export const getAttachmentPolicy = () => get<AttachmentPolicy>('/chat/attachments/policy')
// 上传即解析，服务端读完才返回；长 PDF 要十几秒，超时放宽到 90 秒（默认 30 秒）
export const uploadAttachment = (agentId: number, file: File, signal?: AbortSignal) => {
  const fd = new FormData()
  fd.append('agent_id', String(agentId))
  fd.append('file', file)
  return client.post('/chat/attachments', fd, { timeout: 90_000, signal }) as unknown as Promise<ChatAttachment>
}
// 移除上传了还没发送的附件；已随消息发送的删不掉（随会话一起删除）
export const deleteAttachment = (id: number) => del(`/chat/attachments/${id}`)

// ===== 对话流式接口（SSE，docs/04 第 5 节）=====
// axios 不支持浏览器端 SSE 流式读取，此处用 fetch 直连；凭据读取、401 与错误文案的口径与 client 拦截器、utils/errors 一致。
// 协议约定：响应为 SSE 事件流，每个事件以 \n\n 分隔，事件体是 JSON，形如 {"type": "<事件类型>", ...}，事件类型见 streamSse 内的 switch。
// 调用链的一步（docs/04 第 5 节 trace 事件；后端 services/chat_trace.py 定义，全平台共用）
export type TraceStepType = 'rewrite' | 'retrieve' | 'llm' | 'tool'
export interface TraceStep {
  id: string
  type: TraceStepType | string
  name: string
  status: 'success' | 'error' | 'denied' | string
  started_at: string
  duration_ms: number
  input: any
  output: any
  meta: Record<string, any>
}
// 检索步骤 output 里的一条命中：只有定位与各项分数，正文在 citations 里（按 chunk_id 对上）
export interface TraceHit {
  chunk_id: number
  doc_id: number | null
  doc_name: string | null
  score: number
  vector_score: number | null
  keyword_score: number | null
  rerank_score: number | null
  location: { type?: string; page?: number; row?: number; heading?: string }
}
// 调试专有：实际发给模型的系统提示词，以及 done 里的耗时与成本
export interface PromptInfo { system_prompt: string; history_count: number }
export interface DebugMetrics {
  first_token_ms: number | null
  latency_ms: number
  cost: number | null
  model_id: number
  model_name: string
  // 只有装配页调试有：提示词调试台不检索、也没有草稿与线上之分
  retrieval_ms?: number
  config_source?: 'inline' | 'draft' | 'live'
}

// 本轮绑定了、但当前检索不了的知识库（向量模型被停用/删除，2026-11-18 起随 citations 事件追加下发）。
// 没有它，用户看到"回答里没引用"分不清是库里确实没内容还是库坏了。
export interface KbUnsearchable { kb_id: number; kb_name: string; reason: string }

// 一轮对话的定位（docs/15 CH-06）：建流时从响应头 X-Conversation-Id / X-User-Message-Id 读出，早于任何事件。
// 使用者中途点"停止"时收不到 done，靠它才知道首轮新建的会话 id 与这一轮问题的 id（之后才能重新生成 / 编辑这句）
export interface TurnStart { conversation_id: number | null; user_message_id: number | null }
export interface ChatStreamHandlers {
  onStart?: (evt: TurnStart) => void
  onCitations?: (citations: any[], kbUnsearchable: KbUnsearchable[]) => void
  onDelta?: (content: string) => void
  // 推理内容（思维链）增量。DeepSeek 系模型会给，其他模型可能完全没有，没有时不会回调
  onReasoning?: (content: string) => void
  onToolCall?: (tc: { id?: string; name?: string; arguments?: any }) => void
  onToolResult?: (tr: { tool_call_id?: string; content?: string }) => void
  // 以错误结束：message_id 是落库的那条 failed 回答、user_message_id 是这一轮的问题（docs/15 CH-06；调试不落库，两者都没有）。
  // interrupted：不是出错，是有人在运行记录里取消了这一轮（docs/15 OP-10），服务端按 cancelled 落库
  onError?: (message: string, evt: { message_id?: number; user_message_id?: number; interrupted: boolean }) => void
  onPrompt?: (prompt: PromptInfo) => void // 仅调试
  onTrace?: (step: TraceStep) => void // 仅调试
  onDone?: (evt: ChatDone) => void
}
// 流结束：回传会话 id、本轮运行记录 id（可跳到运行详情）、回答与问题的消息 id 与用量；调试不带会话与消息 id，多带 metrics
export interface ChatDone {
  conversation_id?: number
  run_id?: number
  message_id?: number
  user_message_id?: number
  usage?: ChatTokenUsage
  metrics?: DebugMetrics
  fallback_from_model_id?: number // 非空 = 主模型当时不可用，这一轮由备用模型回答（docs/15 RS-03）
  title_pending?: boolean // 服务端正在后台给这个会话起标题，过几秒来取（docs/15 CH-20）
}

// 只对智能体对话、模型对话与分享访客生效（docs/15 CH-06，2026-12-14 起），两者互斥、都必须带 conversation_id、不能与 client_message_id 同用：
// regenerate：重新生成最后一轮——后端不新增用户消息，把最后一个问题之后的回答打失效标记再重答；message 须等于会话里最后一个问题。
// edit_message_id：编辑这条问题后重答——它和之后的消息打失效标记，message 是编辑后的新问题
// attachment_ids：随这条消息发送的附件，只有智能体对话支持（docs/15 CH-13）；重新生成与编辑沿用原问题的附件，不能带
export interface ChatPayload { message: string; conversation_id: number | null; regenerate?: boolean; edit_message_id?: number; attachment_ids?: number[] }
// 发送函数：对话组件与 useChatStream 不绑定具体接口，由页面注入（登录对话、装配页调试、分享访客各一个）
export type ChatTransport = (payload: ChatPayload, handlers: ChatStreamHandlers, signal: AbortSignal) => Promise<number | null>

// fetch 请求（SSE 与分享访客接口）的非 2xx：带上 HTTP 状态码，调用方据此分支（访客页按 404 / 403 / 401 显示不同状态页）
export class RequestError extends Error {
  status: number
  constructor(message: string, status: number) {
    super(message)
    this.status = status
  }
}

// 非 2xx 的错误文案：422 是 FastAPI 的逐字段数组，取首条 msg（此前直接显示成 [object Object]）；5xx 拼上追踪 ID
export async function responseErrorText(res: Response): Promise<string> {
  const body = await res.json().catch(() => ({})) as { detail?: unknown; trace_id?: string }
  const detail = body.detail
  let text = ''
  if (Array.isArray(detail)) text = String((detail[0] as { msg?: string } | undefined)?.msg || '').replace(/^Value error, /, '')
  else if (typeof detail === 'string') text = detail
  text = text || '请求失败'
  const traceId = body.trace_id || res.headers.get('x-request-id')
  return res.status >= 500 && traceId ? `${text}（trace: ${traceId}）` : text
}

// 通用 SSE 流：POST JSON，逐个事件回调，返回流结束时最新的 conversation_id（首条消息时新会话的 id 在 done 事件里首次出现）。
// 登录对话、装配页调试、分享访客都是它的薄封装，新增事件类型在下面的 switch 里加分支。
// 令牌来源与 401 处理默认是平台登录态（与 axios 拦截器一样清登录态回登录页）；分享访客页注入访客令牌、自己的 401 处理
// 与响应头读取（访客令牌换发在 X-Share-Token，docs/15 3.6）
export interface SseAuth {
  token: () => string | null
  onUnauthorized: (detail?: string) => void
  onResponse?: (res: Response) => void
}
const PLATFORM_AUTH: SseAuth = { token: () => localStorage.getItem('token'), onUnauthorized: clearLoginAndRedirect }

// 流读取的空闲超时。后端 sse_stream 每 15 秒发一次心跳（": ping"），
// 留两倍余量：30 秒内一个字节都没有，就认定连接已死。
const SSE_IDLE_TIMEOUT_MS = 30_000

// 带超时的 read：超时抛 IdleTimeout，由调用方转成用户可读的错误。
// 必须 clearTimeout 并 cancel 底层流，否则定时器泄漏、reader 也不会被回收。
class SseIdleTimeout extends Error {
  constructor() {
    super('连接已中断（30 秒没有收到数据），请重试')
    this.name = 'SseIdleTimeout'
  }
}

async function readWithTimeout(
  reader: ReadableStreamDefaultReader<Uint8Array>,
  timeoutMs: number,
): Promise<ReadableStreamReadResult<Uint8Array>> {
  let timer: number | undefined
  const timeout = new Promise<never>((_, reject) => {
    timer = window.setTimeout(() => reject(new SseIdleTimeout()), timeoutMs)
  })
  try {
    return await Promise.race([reader.read(), timeout])
  } catch (e) {
    // 超时后必须主动 cancel，不然这个 reader 会一直占着连接
    if (e instanceof SseIdleTimeout) void reader.cancel().catch(() => {})
    throw e
  } finally {
    if (timer !== undefined) window.clearTimeout(timer)
  }
}
export async function streamSse(url: string, body: ChatPayload | DebugChatPayload | PromptDebugPayload, handlers: ChatStreamHandlers, signal?: AbortSignal, auth: SseAuth = PLATFORM_AUTH): Promise<number | null> {
  const token = auth.token()
  const res = await fetch('/api/v1' + url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...(token ? { Authorization: 'Bearer ' + token } : {}) },
    body: JSON.stringify(body),
    signal, // 传入 AbortSignal 即可由调用方（"停止"按钮）中断整个流
  })
  auth.onResponse?.(res)
  if (res.status === 401) {
    const detail = await res.json().then((b) => (typeof b?.detail === 'string' ? b.detail : undefined), () => undefined) // 响应体不是 JSON 时没有原因可带
    auth.onUnauthorized(detail)
    throw new RequestError(detail || '登录已失效，请重新登录', 401)
  }
  if (!res.ok) throw new RequestError(await responseErrorText(res), res.status)
  if (!res.body) throw new Error('响应无内容')

  // SSE 解析：按 \n\n 切分事件块；buffer 保留未成块的残片，
  // 防止一次 read 只返回半个事件（网络分包），下轮继续拼接
  const reader = res.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  let newCid: number | null = 'conversation_id' in body ? body.conversation_id : null
  // 一轮的定位头（调试不建会话，没有这两个头）：先于任何事件交给调用方，中途停止也不丢
  const headerId = (name: string) => { const v = Number(res.headers.get(name)); return Number.isInteger(v) && v > 0 ? v : null }
  const start: TurnStart = { conversation_id: headerId('x-conversation-id'), user_message_id: headerId('x-user-message-id') }
  if (start.conversation_id) {
    newCid = start.conversation_id
    handlers.onStart?.(start)
  }

  while (true) {
    // 读超时：后端每 SSE_IDLE_TIMEOUT 秒发一次心跳注释帧，所以这么久还没有任何字节，
    // 说明连接已经死了（上游半开、中间设备掐断、服务器进程没了），而不是"模型还在想"。
    // 不设这个超时的话 reader.read() 会永远挂着：界面停在"正在思考"，停止按钮之外无路可走。
    const { done, value } = await readWithTimeout(reader, SSE_IDLE_TIMEOUT_MS)
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    const parts = buffer.split('\n\n')
    buffer = parts.pop() || ''
    for (const part of parts) {
      // 只处理 data: 行；SSE 的注释行/空行直接跳过
      if (!part.startsWith('data: ')) continue
      let evt: any
      // 单个事件体解析失败不影响整体流，跳过继续
      try { evt = JSON.parse(part.slice(6)) } catch { continue }
      switch (evt.type) {
        case 'citations':
          handlers.onCitations?.(evt.citations || [], evt.kb_unsearchable || [])
          break
        case 'delta':
          handlers.onDelta?.(evt.content || '')
          break
        case 'reasoning':
          handlers.onReasoning?.(evt.content || '')
          break
        case 'tool_call':
          handlers.onToolCall?.({ id: evt.id, name: evt.name, arguments: evt.arguments })
          break
        case 'tool_result':
          handlers.onToolResult?.({ tool_call_id: evt.tool_call_id, content: evt.content })
          break
        case 'error':
          handlers.onError?.(evt.message || '', {
            message_id: evt.message_id ?? undefined, user_message_id: evt.user_message_id ?? undefined, interrupted: evt.finished_reason === 'interrupted',
          })
          break
        case 'prompt':
          handlers.onPrompt?.({ system_prompt: evt.system_prompt || '', history_count: evt.history_count ?? 0 })
          break
        case 'trace':
          if (evt.step) handlers.onTrace?.(evt.step)
          break
        case 'done':
          // 流结束：回传会话 id、运行 id 与 usage，新会话的 id 在此首次出现
          handlers.onDone?.({ conversation_id: evt.conversation_id, run_id: evt.run_id, message_id: evt.message_id,
            user_message_id: evt.user_message_id ?? undefined, usage: evt.usage, metrics: evt.metrics, fallback_from_model_id: evt.fallback_from_model_id,
            title_pending: evt.title_pending })
          if (evt.conversation_id) newCid = evt.conversation_id
          break
      }
    }
  }
  // 返回最新 conversation_id：首条消息时为新建会话的 id（null→数字），供页面刷新会话列表
  return newCid
}

// 登录用户与已发布智能体对话
export const chatAgentStream = (agentId: number, payload: ChatPayload, handlers: ChatStreamHandlers, signal?: AbortSignal) =>
  streamSse(`/agents/${agentId}/chat`, payload, handlers, signal)

// 模型对话：直接和某个模型聊天，没有工具与知识库；事件结构与智能体对话完全一致，因此共用同一个 streamSse
export const chatModelStream = (modelId: number, payload: ChatPayload, handlers: ChatStreamHandlers, signal?: AbortSignal) =>
  streamSse(`/models/${modelId}/chat`, payload, handlers, signal)

// 工作流对话：一句话触发一次运行；节点进度借 tool_call / tool_result 事件推送，最终回答走 delta
export const chatWorkflowStream = (workflowId: number, payload: ChatPayload, handlers: ChatStreamHandlers, signal?: AbortSignal) =>
  streamSse(`/workflows/${workflowId}/chat`, payload, handlers, signal)

// 装配页当场调试（docs/04 4.5）：调试历史由前端带上；inline 时 config 是编辑器当前内容（含未保存修改）
export interface DebugHistoryItem { role: 'user' | 'assistant'; content: string }
export interface DebugChatPayload {
  message: string
  history: DebugHistoryItem[]
  config_source: 'inline' | 'draft' | 'live'
  config?: AgentInput
}
export const chatDebugStream = (agentId: number, payload: DebugChatPayload, handlers: ChatStreamHandlers, signal?: AbortSignal) =>
  streamSse(`/agents/${agentId}/debug-chat`, payload, handlers, signal)

// 提示词调试台（docs/04 4.16，docs/15 RS-12）：拿还没保存的提示词问一次指定模型；并排比较几个模型就是同时发几个
export interface PromptDebugPayload {
  content: string
  variables: PromptVariable[]
  values: Record<string, string>
  model_id: number
  params: ModelParams
  message: string
  history: DebugHistoryItem[]
}
export const debugPromptStream = (payload: PromptDebugPayload, handlers: ChatStreamHandlers, signal?: AbortSignal) =>
  streamSse('/prompt-templates/debug', payload, handlers, signal)
