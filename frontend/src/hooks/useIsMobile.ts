import { useEffect, useState } from 'react'

// 窄屏判定：对话页 768px（低于此宽度左侧会话栏收进抽屉），与 AppLayout 的 1024px 分开
// —— 工作台要横向放会话栏 + 阅读列，比整体壳层的断点更早需要收拢。
// 只依赖 matchMedia：不受缓存里的 UA / 宽高比影响，横竖屏切换也能立刻响应。
export function useIsMobile(breakpoint = 768) {
  const query = `(max-width: ${breakpoint - 1}px)`
  const [isMobile, setIsMobile] = useState(() => (
    typeof window === 'undefined' ? false : window.matchMedia(query).matches
  ))

  useEffect(() => {
    const mq = window.matchMedia(query)
    const onChange = () => setIsMobile(mq.matches)
    onChange()
    mq.addEventListener('change', onChange)
    return () => mq.removeEventListener('change', onChange)
  }, [query])

  return isMobile
}
