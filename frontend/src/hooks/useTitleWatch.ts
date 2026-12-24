import { useCallback, useEffect, useRef } from 'react'
import { getConversation, type ConversationRow } from '../api'

// 等服务端在后台给新会话起好标题（docs/15 CH-20）：done 里带 title_pending 时调 watch，
// 隔几秒取一次会话，标题不再是首句截断就交给 onReady。模型起标题一般 1～5 秒；三次都没等到就算了，
// 下次加载列表自然会看到新标题 —— 不值得为它一直轮询。
const DELAYS_MS = [2000, 3000, 5000]

export function useTitleWatch(onReady: (row: ConversationRow) => void) {
  const timerRef = useRef<number | undefined>(undefined)
  const onReadyRef = useRef(onReady)
  useEffect(() => { onReadyRef.current = onReady })
  const stop = useCallback(() => window.clearTimeout(timerRef.current), [])
  useEffect(() => stop, [stop])

  return useCallback((conversationId: number) => {
    const check = (round: number) => {
      timerRef.current = window.setTimeout(async () => {
        try {
          const row = await getConversation(conversationId)
          if (row.title_source && row.title_source !== 'auto') { onReadyRef.current(row); return }
        } catch {
          return // 会话刚被删掉或网络断了：标题是锦上添花，不为它弹错误
        }
        if (round + 1 < DELAYS_MS.length) check(round + 1)
      }, DELAYS_MS[round])
    }
    stop()
    check(0)
  }, [stop])
}
