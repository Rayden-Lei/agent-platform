// 分享页嵌进别的网站时的两件事（docs/15 PB-08）：认出是哪种嵌法，以及和宿主页里的 public/embed.js 说话。

// page：直接用 iframe 放进页面；bubble：由 embed.js 的悬浮气泡打开；null：没有嵌入，就是普通分享页
export type EmbedMode = 'page' | 'bubble' | null
export const embedModeOf = (search: string): EmbedMode => {
  const value = new URLSearchParams(search).get('embed')
  return value === '1' ? 'page' : value === 'bubble' ? 'bubble' : null
}

type HostMessage = { type: 'close' } | { type: 'closable'; value: boolean }
// 宿主网站的地址页面拿不到（也不需要）：消息里只有开关状态，没有任何对话内容，发给谁都无妨。
// 收信的一侧（embed.js）按 iframe 窗口与平台来源两头核对
export const postToHost = (message: HostMessage) => {
  if (window.parent !== window) window.parent.postMessage({ source: 'agent-embed', ...message }, '*')
}
export const closeEmbed = () => postToHost({ type: 'close' })
