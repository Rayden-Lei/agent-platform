// 围栏代码块：顶部细栏是语言标签 + 复制按钮，代码体在 pre 里横向滚动（docs/15 CH-12、D-27）。
// 高亮库按需懒加载（highlight.ts 是独立分块），首屏不下载；流式输出时文本一直在变，
// 所以等文本连续 300ms 不变（或消息输出完）才高亮，未高亮期间直接显示原文，不闪白、不丢内容。
import { Children, isValidElement, useEffect, useRef, useState, type ReactNode } from 'react'
import { copyText } from '../../utils/clipboard'

// 单个代码块超过这个长度不高亮：highlight.js 同步跑在主线程，2 万字符（约 800 行）已要几十毫秒
const MAX_HIGHLIGHT_CHARS = 20000
// 流式输出时每来一个 delta 都会重渲，文本连续这么久没变才认为输出告一段落
const HIGHLIGHT_DELAY_MS = 300

// 模块级缓存：同一页面多个代码块只加载一次库；失败要放回 null，否则一次网络抖动会让整页都不再尝试
let highlighter: Promise<typeof import('./highlight')> | null = null
function loadHighlighter() {
  if (!highlighter) {
    highlighter = import('./highlight').catch((err) => {
      highlighter = null
      throw err
    })
  }
  return highlighter
}

// 围栏上写的那串语言名 → highlight.js 的注册名。highlight.js 自带多数别名，这里补它不认的写法
const LANG_ALIASES: Record<string, string> = {
  py: 'python',
  js: 'javascript',
  jsx: 'javascript',
  ts: 'typescript',
  tsx: 'typescript',
  sh: 'bash',
  shell: 'bash',
  zsh: 'bash',
  yml: 'yaml',
  md: 'markdown',
  html: 'xml',
  xhtml: 'xml',
  svg: 'xml',
  patch: 'diff',
}
// 这几种按"没写语言"处理：不高亮，标签显示"代码"
const PLAIN_LANGUAGES = new Set(['', 'text', 'txt', 'plain', 'plaintext'])

// 从 ```lang 的 className（language-xxx）里取语言名；没有 className 就是没写语言的围栏代码
function languageOf(className: string | undefined): string | null {
  const match = /(?:^|\s)language-([\w+#.-]+)/.exec(className || '')
  if (!match) return null
  const name = match[1].toLowerCase()
  if (PLAIN_LANGUAGES.has(name)) return null
  return LANG_ALIASES[name] || name
}

// react-markdown 传给 pre 的 children 是渲染好的 <code>：语言在外层 code 的 className 上，
// 原文在它的 children 里。不按"有没有 className"判断是不是块级代码（没写语言的围栏代码没有 className），
// 块级/行内的区分由 AnswerMarkdown 只在 pre 分支挂这个组件来保证。
function codeElement(children: ReactNode) {
  const first = Children.toArray(children)[0]
  return isValidElement<{ className?: string; children?: ReactNode }>(first) ? first : null
}

// 取纯文本：复制的是原始代码，不是高亮后的 HTML
function textOf(node: ReactNode): string {
  if (typeof node === 'string' || typeof node === 'number') return String(node)
  if (Array.isArray(node)) return node.map(textOf).join('')
  if (isValidElement<{ children?: ReactNode }>(node)) return textOf(node.props.children)
  return ''
}

export default function CodeBlock({ children }: { children?: ReactNode }) {
  const codeEl = codeElement(children)
  // 围栏代码的文本末尾带一个换行（remark 生成），复制与高亮都去掉，避免多出一行空行
  const code = textOf(children).replace(/\n$/, '')
  const lang = languageOf(codeEl?.props.className)

  // 记下"这份 HTML 对应哪段代码"：文本一变就自动退回原文，不用先 setHtml(null) 再渲染一次
  const [rendered, setRendered] = useState<{ code: string; html: string } | null>(null)
  const [copied, setCopied] = useState(false)
  const copiedTimer = useRef<number | undefined>(undefined)

  useEffect(() => {
    return () => {
      if (copiedTimer.current) window.clearTimeout(copiedTimer.current)
    }
  }, [])

  useEffect(() => {
    if (!lang || code.length > MAX_HIGHLIGHT_CHARS) return
    let cancelled = false
    const timer = window.setTimeout(() => {
      loadHighlighter()
        .then((mod) => {
          const html = mod.highlightCode(code, lang)
          // 组件已卸载或文本又变了：丢弃这次结果，不 setState
          if (cancelled || !html) return
          setRendered({ code, html })
        })
        // 懒加载失败就不高亮、继续显示原文，不影响回答本身；下次挂载还会重试
        .catch(() => undefined)
    }, HIGHLIGHT_DELAY_MS)
    return () => {
      cancelled = true
      window.clearTimeout(timer)
    }
  }, [code, lang])

  async function onCopy() {
    // 复制失败（http 下没有剪贴板、Safari 失焦或权限被拒）时 copyText 已给出"请手动复制"的提示，
    // 按钮不能再切成"已复制"，否则两个提示互相矛盾
    if (!(await copyText(code, '代码'))) return
    setCopied(true)
    if (copiedTimer.current) window.clearTimeout(copiedTimer.current)
    copiedTimer.current = window.setTimeout(() => setCopied(false), 1600)
  }

  const html = rendered && rendered.code === code ? rendered.html : null

  return (
    <div className="code-block">
      <div className="code-block-bar">
        <span className="code-block-lang">{lang || '代码'}</span>
        <button type="button" className="code-block-copy" onClick={onCopy}>
          {copied ? '已复制' : '复制'}
        </button>
      </div>
      <pre className="code-block-pre">
        {html ? (
          // html 只能是 highlight.js 的输出（它已把原文转义进 span）；绝不能把原文塞进 innerHTML
          <code key="highlighted" className={lang ? 'hljs language-' + lang : 'hljs'} dangerouslySetInnerHTML={{ __html: html }} />
        ) : (
          // 未高亮时直接渲染纯文本：围栏代码里没有别的节点，原文与 markdown 渲染结果一致
          <code key="raw" className={lang ? 'language-' + lang : undefined}>
            {code}
          </code>
        )}
      </pre>
    </div>
  )
}
