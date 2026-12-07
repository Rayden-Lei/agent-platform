// 助手回答的 Markdown 渲染组件：把正文里的 [n] 引用标记转换成可悬浮查看来源详情的角标链接。
// 同时支持数学公式（remark-math + rehype-katex）：模型常把算式写成 \[ ... \] 或 $...$，
// 不渲染的话用户会看到 "\times" 这种 LaTeX 源码。
import { useMemo } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import remarkMath from 'remark-math'
import rehypeKatex from 'rehype-katex'
import 'katex/dist/katex.min.css'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/shadcn/popover'
import CodeBlock from './CodeBlock'
import type { Citation } from './types'

// 匹配回答里的引用标记 [1]、[2]、[1, 2]，但不匹配 markdown 链接 [text](url)。
// 仅当存在 citations 时才开启转换，避免无来源时误改正文。
// 注意：数学公式的 \[ ... \] 定界符会被这里误判成 [数字]，所以下面先做保护再替换。
const CITE_PATTERN = /(?<!\])\[(\d+(?:\s*,\s*\d+)*)\](?!\()/g

// 把正文里的 [1]、[1, 2] 等引用标记替换为 citation:// 协议链接，交给下方 a 渲染分支转成角标
function toCitationLinks(content: string): string {
  return content.replace(CITE_PATTERN, (_match, nums: string) => {
    const idx = nums.replace(/\s+/g, '')
    return '[' + nums + '](citation://' + idx + ')'
  })
}

// 引用角标的悬浮卡片：展示来源文档名、相关度与内容片段（超长截断）
function CitationPopover({ citation, index }: { citation?: Citation; index: number }) {
  const text = citation?.content ? String(citation.content) : ''
  const clipped = text.length > 240 ? text.slice(0, 240) + '…' : text
  return (
    <div className="max-w-[320px]">
      <div className="mb-1.5 flex items-center gap-2">
        <span className="text-[13px] font-semibold">{citation?.doc_name || '来源 ' + index}</span>
        {typeof citation?.score === 'number' && (
          <span className="rounded bg-secondary px-1.5 py-0.5 text-[11px] text-primary">相关度 {citation.score.toFixed(2)}</span>
        )}
      </div>
      <div className="text-[12.5px] leading-[1.7] text-muted-foreground">{clipped || '无内容'}</div>
    </div>
  )
}

// 一组引用角标：按编号从 1 开始取 citations 中对应来源，逐个包上 Popover
// 触屏没有悬停，所以点按也要能看到出处（docs/15 CH-14）：Popover 默认点击触发，悬停由外层 Tooltip 语义不需要另配
function CitationMark({ indices, citations }: { indices: number[]; citations: Citation[] }) {
  return (
    <>
      {indices.map((idx) => {
        const citation = citations[idx - 1]
        return (
          <Popover key={idx}>
            <PopoverTrigger asChild>
              <sup className="citation-mark">{idx}</sup>
            </PopoverTrigger>
            <PopoverContent align="center" className="w-auto p-3">
              <CitationPopover citation={citation} index={idx} />
            </PopoverContent>
          </Popover>
        )
      })}
    </>
  )
}

// 主组件：仅在存在 citations 时把 [n] 转成引用链接，避免污染无来源的正文；
// 通过 react-markdown 渲染 GFM + 数学公式，并自定义 a 渲染器拦截 citation:// 链接
export default function AnswerMarkdown({ content, citations }: { content: string; citations?: Citation[] }) {
  const hasCitations = Array.isArray(citations) && citations.length > 0
  const transformed = useMemo(() => {
    if (!hasCitations) return content
    return toCitationLinks(content)
  }, [content, hasCitations])

  return (
    <div className="markdown-body">
      <ReactMarkdown
        remarkPlugins={[remarkGfm, remarkMath]}
        rehypePlugins={[[rehypeKatex, { throwOnError: false, strict: false, output: 'html' }]]}
        components={{
          // 围栏代码（有无语言都算）交给 CodeBlock：语言标签 + 复制 + 懒加载高亮；
          // 行内代码不走这里，仍是普通 <code>（docs/15 CH-12）
          pre({ children }) {
            return <CodeBlock>{children}</CodeBlock>
          },
          // 宽表格只在表格内部横向滚动，不把消息区 / 页面撑出横向滚动条
          table({ children }) {
            return (
              <div className="markdown-table-scroll">
                <table>{children}</table>
              </div>
            )
          },
          a({ href, children }) {
            // 拦截 citation:// 链接：拆出编号列表渲染成引用角标；普通链接照常新窗口打开
            if (typeof href === 'string' && href.startsWith('citation://')) {
              const indices = href
                .slice('citation://'.length)
                .split(',')
                .map((n) => parseInt(n, 10))
                .filter((n) => !Number.isNaN(n))
              return <CitationMark indices={indices} citations={citations || []} />
            }
            return (
              <a href={href} target="_blank" rel="noreferrer">
                {children}
              </a>
            )
          },
        }}
      >
        {transformed}
      </ReactMarkdown>
    </div>
  )
}
