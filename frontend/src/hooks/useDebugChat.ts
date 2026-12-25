import { useCallback, useEffect, useRef, useState } from 'react'
import type { ChatStreamHandlers, ChatTransport, DebugHistoryItem } from '../api'
import { useChatStream } from '../components/chat/useChatStream'
import type { Msg } from '../components/chat/types'

// 调试对话的状态（docs/15 3.4、RS-12）：装配页调试与提示词调试台共用。历史只在页面内存里，不进会话列表。
// 发送状态机复用 useChatStream，这里只管"带哪些历史"和"重新生成"的语义；具体请求由调用方给。
const DEBUG_HISTORY_MAX_ITEMS = 40 // 与后端 DebugHistory 的上限一致（条数、总字数），超出从最早的一问一答开始丢
const DEBUG_HISTORY_MAX_CHARS = 64000

export type DebugAsk = (message: string, history: DebugHistoryItem[], handlers: ChatStreamHandlers, signal: AbortSignal) => Promise<number | null>

// 只带完整的一问一答：以错误结束或没有回答的那一轮不带给下一轮——失败回答的正文是出错前的半截，
// 带过去等于让模型接着一段残缺的"自己的回答"往下说（与服务端 conversation_service.context_messages 同一口径）
function toHistory(messages: Msg[]): DebugHistoryItem[] {
  const out: DebugHistoryItem[] = []
  let i = 0
  while (i + 1 < messages.length) {
    const question = messages[i]
    const answer = messages[i + 1]
    if (question.role !== 'user' || answer.role !== 'assistant') { i += 1; continue }
    if (answer.status !== 'failed' && answer.content) out.push({ role: 'user', content: question.content }, { role: 'assistant', content: answer.content })
    i += 2
  }
  const chars = () => out.reduce((sum, h) => sum + h.content.length, 0)
  while (out.length > DEBUG_HISTORY_MAX_ITEMS || chars() > DEBUG_HISTORY_MAX_CHARS) out.splice(0, 2)
  return out
}

export function useDebugChat(ask: DebugAsk) {
  const [messages, setMessages] = useState<Msg[]>([])
  const messagesRef = useRef(messages)
  messagesRef.current = messages
  // 每次发送都取最新的 ask：里面读的是编辑器当前内容
  const askRef = useRef(ask)
  askRef.current = ask
  // 本轮要带的历史在发送前算好：发送时消息列表已追加了本轮的提问与占位回答
  const historyRef = useRef<DebugHistoryItem[]>([])
  const transport = useCallback<ChatTransport>((payload, handlers, signal) => askRef.current(payload.message, historyRef.current, handlers, signal), [])
  const chat = useChatStream(messages, setMessages, { transport, conversationId: null, onConversationCreated: () => undefined })

  // 离开页面、关掉这一栏时停下：没人看的回答继续生成只是白花 token
  const stopRef = useRef(chat.stop)
  stopRef.current = chat.stop
  useEffect(() => () => stopRef.current(), [])

  const send = (text: string) => {
    historyRef.current = toHistory(messagesRef.current)
    chat.send(text)
  }
  // 重新生成 = 去掉最后一问一答、用之前的历史重发同一个问题（不照搬线上"再追加一条相同的提问"）
  const regenerate = () => {
    const current = messagesRef.current
    const idx = current.map((m) => m.role).lastIndexOf('user')
    if (idx < 0 || chat.sending) return
    historyRef.current = toHistory(current.slice(0, idx))
    setMessages((prev) => prev.slice(0, idx))
    chat.send(current[idx].content)
  }
  const clear = () => { chat.stop(); setMessages([]) }
  return { messages, sending: chat.sending, send, stop: chat.stop, regenerate, clear }
}
