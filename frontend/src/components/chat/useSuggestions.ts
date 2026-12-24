import { useCallback, useEffect, useRef } from 'react'
import { suggestQuestions } from '../../api'
import type { Msg } from './types'

// 追问建议（docs/15 CH-16）：答完一轮后去要几个"接着可以问"的问题，挂到那条回答上。
// 页面在使用者又发了新消息时调 cancel；离开页面自动断开 —— 断开后服务端会一并取消那次模型调用，把算力让给新问题。
export function useSuggestions(setMessages: React.Dispatch<React.SetStateAction<Msg[]>>) {
  const abortRef = useRef<AbortController | null>(null)
  const cancel = useCallback(() => { abortRef.current?.abort(); abortRef.current = null }, [])
  useEffect(() => cancel, [cancel])

  const request = useCallback(async (conversationId: number, messageId: number) => {
    cancel()
    const controller = new AbortController()
    abortRef.current = controller
    try {
      const { items } = await suggestQuestions(conversationId, messageId, controller.signal)
      if (items.length === 0) return
      // 按消息 id 对上再写：等的这几秒里可能已经切到别的会话
      setMessages((prev) => prev.map((m) => (m.id === messageId ? { ...m, suggestions: items } : m)))
    } catch {
      // 被新消息打断、网络断开、智能体刚被关掉这个功能：没有建议就不显示，不打扰使用者（服务端失败时有日志）
    }
  }, [cancel, setMessages])

  return { request, cancel }
}
