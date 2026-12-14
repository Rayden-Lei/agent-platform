import type { ReactNode } from 'react'
import { ArrowRight, Sparkles } from 'lucide-react'

// 空态：一句话说明"现在在跟谁说话"，下面给几条可以直接点的起步问题。
// 参考 Codex 的开场：不摆大插画、不堆说明文字，图标克制、问题列表占主要位置 —— 用户看完就知道第一句该说什么。
interface Props {
  title: string
  description?: string | null
  icon?: ReactNode
  /** 起步问题：点击直接发送（不是填进输入框），发送中由父级禁用 */
  starters?: string[]
  onPickStarter?: (question: string) => void
  disabled?: boolean
  /** 底部一行说明（能力提示等），不传则不显示 */
  hint?: string
}

export default function ChatWelcome({ title, description, icon, starters = [], onPickStarter, disabled, hint }: Props) {
  return (
    // 手机上由消息区把空态垂直居中（MessageList），这里只留一点底部余量让视觉重心略偏上；桌面贴顶，用顶部留白定位
    <div className="chat-welcome flex w-full flex-col items-center px-4 pb-8 md:pb-0 md:pt-[clamp(24px,12vh,108px)]">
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
              <span className="min-w-0 flex-1 truncate">{s}</span>
              <ArrowRight className="size-3.5 shrink-0 opacity-0 transition-opacity group-hover:opacity-100" aria-hidden="true" />
            </button>
          ))}
        </div>
      )}

      {hint && (
        <p className="m-0 mt-6 text-[11.5px]" style={{ color: 'var(--fg-subtle)' }}>{hint}</p>
      )}
    </div>
  )
}

// 起步问题模板：后端生成接口就绪前先用中性问题兜底（见方案 P1），不写业务假设，避免答非所问。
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
