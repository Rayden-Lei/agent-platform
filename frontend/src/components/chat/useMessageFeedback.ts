import { useCallback, useRef, useState, type Dispatch, type SetStateAction } from 'react'
import { toast } from 'sonner'
import { clearMessageFeedback, saveMessageFeedback } from '../../api'
import { errorText } from '../../utils/errors'
import type { FeedbackPayload, Msg } from './types'

// 助手回答的赞 / 踩（docs/15 CH-09）：成功后只替换这一条消息的 feedback，
// 不整段重拉历史（否则滚动位置与流式状态都会被打断）。错误 toast 显示后端 detail。
// 进行中的请求按消息 id 记录：提交一条反馈时只禁用那一条消息的按钮，其余回答照常可点。
export function useMessageFeedback(setMessages: Dispatch<SetStateAction<Msg[]>>, conversationId: number | null) {
  const [pendingIds, setPendingIds] = useState<ReadonlySet<number>>(() => new Set())
  // 防重复提交的权威是 ref：state 只负责渲染，避免连点时读到上一次渲染的旧集合
  const inFlight = useRef(new Set<number>())

  const begin = (id: number) => { inFlight.current.add(id); setPendingIds(new Set(inFlight.current)) }
  const end = (id: number) => { inFlight.current.delete(id); setPendingIds(new Set(inFlight.current)) }

  const patch = useCallback((messageId: number, feedback: Msg['feedback']) => setMessages((prev) => (
    prev.map((m) => (m.id === messageId ? { ...m, feedback } : m))
  )), [setMessages])

  const submit = useCallback(async (msg: Msg, payload: FeedbackPayload) => {
    const id = msg.id
    if (!conversationId || !id || inFlight.current.has(id)) return
    begin(id)
    try {
      const saved = await saveMessageFeedback(conversationId, id, {
        rating: payload.rating, reasons: payload.reasons ?? [], comment: payload.comment ?? null,
      })
      patch(id, saved)
      toast.success(payload.rating === 'like' ? '感谢你的反馈' : '已记录，我们会改进')
    } catch (e) {
      toast.error(errorText(e, '提交反馈失败'))
    } finally {
      end(id)
    }
  }, [conversationId, patch])

  const clear = useCallback(async (msg: Msg) => {
    const id = msg.id
    if (!conversationId || !id || inFlight.current.has(id)) return
    begin(id)
    try {
      await clearMessageFeedback(conversationId, id)
      patch(id, null)
    } catch (e) {
      toast.error(errorText(e, '清除反馈失败'))
    } finally {
      end(id)
    }
  }, [conversationId, patch])

  return { submit, clear, pendingIds }
}
