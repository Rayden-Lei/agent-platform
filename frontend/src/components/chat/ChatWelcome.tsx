import type { ReactNode } from 'react'
import { ArrowRight, Sparkles } from 'lucide-react'
import ErrorBoundary from '../common/ErrorBoundary'
import AnswerMarkdown from './AnswerMarkdown'

// 空态：一句话说明"现在在跟谁说话"，下面给几条可以直接点的起步问题。登录对话页、分享访客页、装配页调试面板共用。
// 参考 Codex 的开场：不摆大插画、不堆说明文字，图标克制、问题列表占主要位置 —— 用户看完就知道第一句该说什么。
interface Props {
  title: string
  description?: string | null
  /** 智能体配置的开场白（Markdown，docs/15 AG-06）：只展示，不是一条消息 */
  opening?: string | null
  icon?: ReactNode
  /** 嵌在带边框的面板里（分享页、调试面板）：由消息区垂直居中，不再留顶部余量 */
  compact?: boolean
  /** 起步问题：点击直接发送（不是填进输入框），发送中由父级禁用 */
  starters?: string[]
  onPickStarter?: (question: string) => void
  disabled?: boolean
  /** 底部一行说明（能力提示等），不传则不显示 */
  hint?: string
}

export default function ChatWelcome({ title, description, opening, icon, compact, starters = [], onPickStarter, disabled, hint }: Props) {
  // 手机上由消息区把空态垂直居中（MessageList），这里只留一点底部余量让视觉重心略偏上；桌面贴顶，用顶部留白定位。
  // 有开场白时内容多，顶部只留一点：否则起步问题会被挤到首屏外面
  const spacing = compact ? 'py-2' : `px-4 pb-8 md:pb-0 ${opening ? 'md:pt-3' : 'md:pt-[clamp(24px,12vh,108px)]'}`
  return (
    <div className={`chat-welcome flex w-full flex-col items-center ${spacing}`}>
      <span
        className="flex size-12 items-center justify-center rounded-[16px] sm:size-14 sm:rounded-[18px]"
        style={{ background: 'var(--accent-soft)', color: 'var(--accent)', border: '1px solid color-mix(in srgb, var(--accent) 18%, transparent)' }}
        aria-hidden="true"
      >
        {icon}
      </span>
      <h2 className="m-0 mt-3 text-center text-[20px] font-semibold leading-tight sm:mt-4 sm:text-[22px]" style={{ color: 'var(--fg)' }}>{title}</h2>
      {description && (
        <p className="m-0 mt-2 max-w-[440px] text-center text-[13.5px] leading-[1.75]" style={{ color: 'var(--fg-muted)' }}>
          {description}
        </p>
      )}
      {opening && (
        <div
          className="mt-4 w-full max-w-[560px] rounded-xl px-4 py-3 text-left"
          style={{ background: 'var(--bg-elev)', border: '1px solid var(--border)', color: 'var(--fg)' }}
        >
          {/* 调试面板里它随编辑实时渲染：排版抛错只丢这一块，不能把没保存的编辑内容一起带走；key 变化即重试 */}
          <ErrorBoundary key={opening}><AnswerMarkdown content={opening} /></ErrorBoundary>
        </div>
      )}

      {starters.length > 0 && (
        <div className="mt-5 flex w-full max-w-[560px] flex-col gap-2 sm:mt-7">
          {starters.map((s) => (
            <button
              key={s}
              type="button"
              disabled={disabled}
              onClick={() => onPickStarter?.(s)}
              className="group flex min-h-11 w-full items-center gap-2.5 rounded-xl px-3.5 py-2.5 text-left text-[14px] transition-all duration-150 disabled:opacity-50 md:min-h-0 md:text-[13px]"
              style={{ background: 'var(--bg-soft-2)', border: '1px solid var(--border)', color: 'var(--fg-muted)' }}
              onMouseEnter={(e) => {
                e.currentTarget.style.background = 'var(--bg-elev)'
                e.currentTarget.style.borderColor = 'color-mix(in srgb, var(--accent) 45%, var(--border))'
                e.currentTarget.style.color = 'var(--fg)'
                e.currentTarget.style.transform = 'translateY(-1px)'
                e.currentTarget.style.boxShadow = 'var(--shadow-card)'
              }}
              onMouseLeave={(e) => {
                e.currentTarget.style.background = 'var(--bg-soft-2)'
                e.currentTarget.style.borderColor = 'var(--border)'
                e.currentTarget.style.color = 'var(--fg-muted)'
                e.currentTarget.style.transform = 'none'
                e.currentTarget.style.boxShadow = 'none'
              }}
            >
              <Sparkles className="size-3.5 shrink-0" style={{ color: 'var(--accent)' }} aria-hidden="true" />
              {/* 换行不截断：点了就发出去，发送前得看得到完整的问题（最长 100 字） */}
              <span className="min-w-0 flex-1 break-words">{s}</span>
              <ArrowRight className="size-3.5 shrink-0 opacity-0 transition-opacity group-hover:opacity-100" aria-hidden="true" />
            </button>
          ))}
        </div>
      )}

      {hint && (
        <p className="m-0 mt-6 max-w-[440px] text-center text-[11.5px] leading-relaxed" style={{ color: 'var(--fg-subtle)' }}>{hint}</p>
      )}
    </div>
  )
}

// 中性的兜底问题，不写业务假设，避免答非所问。AGENT_STARTERS 只在登录对话页、且智能体没配开场白与开场问题时用；
// 分享页面向外部访客，不替作者加没配置过的内容。
export const MODEL_STARTERS = [
  '帮我把一段杂乱的想法整理成清晰的提纲',
  '解释一个我不太懂的概念，用生活里的例子',
  '把这段内容改写成更简洁的版本',
]
export const AGENT_STARTERS = [
  '你能帮我做什么？先简单介绍一下',
  '我有一个问题，想听听你的建议',
  '帮我把手上的材料梳理一下重点',
]
