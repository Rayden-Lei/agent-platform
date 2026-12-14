import { useCallback, useEffect, useRef, useState } from 'react'
import { toast } from 'sonner'
import { listMessages } from '../../api'
import { errorText } from '../../utils/errors'
import { toChatMessages } from './messages'
import type { Msg } from './types'

// 会话历史 → 对话面板消息。切换会话先清空，避免旧内容闪在新会话里；
// 请求返回时组件已经切走（cancelled）就丢弃，防止慢请求覆盖当前会话。
//
// adopt(id)：本页刚发出第一条消息、服务端新建了会话时调用（在把 id 写进地址栏之前）。
// 这时消息已经完整在内存里（流式写好的，onDone 也补上了消息 id、用量、运行记录），
// id 落到地址栏不能再"清空 + 重拉"—— 否则回答一结束整列消息先消失再从服务端拉一遍，
// 看起来像整页重新加载，滚动位置也丢了（2026-12-14 使用者反馈）。
export function useConversationMessages(conversationId: number | null) {
  const [messages, setMessages] = useState<Msg[]>([])
  const [loading, setLoading] = useState(false)
  const adoptedRef = useRef<number | null>(null)

  useEffect(() => {
    // 只跳过"刚接手的那个 id"一次：用完即清，之后切走再切回来照常从服务端拉
    const adopted = adoptedRef.current
    adoptedRef.current = null
    if (conversationId && conversationId === adopted) return
    if (!conversationId) { setMessages([]); return }
    let cancelled = false
    setMessages([])
    setLoading(true)
    listMessages(conversationId)
      .then((rows) => { if (!cancelled) setMessages(toChatMessages(rows)) })
      .catch((e) => { if (!cancelled) toast.error(errorText(e, '加载历史失败')) })
      .finally(() => { if (!cancelled) setLoading(false) })
    return () => { cancelled = true }
  }, [conversationId])

  const adopt = useCallback((id: number) => { adoptedRef.current = id }, [])

  return { messages, setMessages, loading, adopt }
}
