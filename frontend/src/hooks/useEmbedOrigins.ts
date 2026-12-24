import { getEmbedOrigins, type AgentShare } from '../api'
import { useAsyncData } from './useAsyncData'

// "嵌入网站"卡片的取数（docs/15 PB-08）：分享开着时查一次分享页实际放行了哪些网站；没开分享不查
export function useEmbedOrigins(share: AgentShare | null) {
  const code = share?.is_enabled && share.code ? share.code : ''
  return useAsyncData(() => getEmbedOrigins(code), [code], { auto: code !== '', errorText: '读取分享页的响应头失败' })
}
