// "嵌入网站"卡片的代码片段（docs/15 PB-08）。智能体名称是用户填的，会放进 HTML 属性里，必须转义，
// 否则名称里一个引号就会让对方网站的页面错乱。
const attr = (value: string) => value.replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;').replace(/>/g, '&gt;')

// 分享地址形如 https://平台地址/s/编号：脚本与页面都在同一个来源下
const originOf = (shareUrl: string) => new URL(shareUrl).origin

export const bubbleSnippet = (shareUrl: string, code: string, title: string) =>
  `<script src="${originOf(shareUrl)}/embed.js" data-code="${attr(code)}" data-title="${attr(title)}" defer></script>`

export const iframeSnippet = (shareUrl: string, title: string) =>
  `<iframe src="${attr(shareUrl)}?embed=1" title="${attr(title)}" allow="clipboard-write"
  style="width: 100%; height: 640px; border: 0"></iframe>`
