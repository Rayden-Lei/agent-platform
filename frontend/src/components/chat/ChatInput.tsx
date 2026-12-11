import { useRef, useState } from 'react'
import { useTheme } from '../../store/theme'
import GlassSurface from '../theme/GlassSurface'

// 输入条：圆角浮岛，底部一排功能位（附件 / 模型名 / 发送）。
// Enter 发送、Shift+Enter 换行；发送中切换为停止。maxLength 与后端 CHAT_MESSAGE_MAX_CHARS 对齐只是体验，
// 超长的权威拒绝在后端（422）。移动端底部叠加安全区（docs/15 CH-14）。
// 输入法组合中按回车是在确认候选词，不发送——rc-textarea 不判断组合态，此前用拼音按回车会发半截拼音。
interface Props {
  disabled?: boolean
  sending: boolean
  onSend: (text: string) => void
  onStop: () => void
  compact?: boolean
  placeholder?: string
  maxLength?: number
  modelName?: string
}

const ICON_SEND = (
  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
    <path d="M12 19V5M5 12l7-7 7 7" />
  </svg>
)
const ICON_STOP = (
  <svg width="12" height="12" viewBox="0 0 24 24" fill="currentColor"><rect x="6" y="6" width="12" height="12" rx="2" /></svg>
)

export default function ChatInput({ disabled, sending, onSend, onStop, compact, placeholder, maxLength, modelName }: Props) {
  const [text, setText] = useState('')
  const [focused, setFocused] = useState(false)
  const glass = useTheme((s) => s.glass)

  const areaRef = useRef<HTMLTextAreaElement>(null)

  const canSend = !!text.trim() && !sending && !disabled
  const send = () => {
    if (!canSend) return
    onSend(text.trim())
    setText('')
    // 发送后回到一行高度
    if (areaRef.current) areaRef.current.style.height = 'auto'
  }

  // 输入条与上方消息阅读列同宽居中（净宽上限 860px），避免宽屏下输入框横跨整屏
  const padY = compact ? 6 : 10
  const padX = compact ? 12 : 18

  return (
    <div
      className="chat-input-bar shrink-0"
      style={{
        paddingTop: padY,
        paddingLeft: padX,
        paddingRight: padX,
        paddingBottom: `calc(${padY}px + env(safe-area-inset-bottom))`,
      }}
    >
      <div
        className="relative mx-auto w-full transition-[border-color,box-shadow]"
        style={{
          maxWidth: compact ? '100%' : 860,
          borderRadius: 'var(--radius-lg)',
          background: glass ? 'color-mix(in srgb, var(--bg-elev) 82%, transparent)' : 'var(--bg-elev)',
          border: `1px solid ${focused ? 'var(--accent)' : 'var(--border-strong)'}`,
          boxShadow: focused ? '0 0 0 3px var(--accent-soft)' : 'var(--shadow-card)',
        }}
      >
        <GlassSurface enabled={glass} cornerRadius={16} />
        <div className="relative" style={{ padding: '11px 14px' }}>
          <textarea
            ref={areaRef}
            value={text}
            disabled={disabled}
            onFocus={() => setFocused(true)}
            onBlur={() => setFocused(false)}
            onChange={(e) => {
              setText(e.target.value)
              // 自适应高度：1–6 行
              const el = e.target
              el.style.height = 'auto'
              el.style.height = `${Math.min(el.scrollHeight, 6 * 23 + 16)}px`
            }}
            onKeyDown={(e) => {
              // 组合态（输入法选词）不发送：keyCode 229 覆盖不带 isComposing 的浏览器
              if (e.nativeEvent.isComposing || e.keyCode === 229) return
              if (e.key === 'Enter' && !e.shiftKey) {
                e.preventDefault()
                send()
              }
            }}
            placeholder={placeholder ?? (disabled ? '请先选择已发布的智能体' : '输入消息，Enter 发送，Shift+Enter 换行')}
            maxLength={maxLength}
            rows={1}
            className="w-full resize-none bg-transparent outline-none text-[14px] leading-[23px]"
            style={{ color: 'var(--fg)', maxHeight: 6 * 23 + 16, minHeight: 23 }}
          />

          <div className="flex items-center gap-1.5 mt-1.5">
            {/* 回形针（附件）已移除：后端没有 /chat/attachments（docs/15 CH-13 未实施），
                摆一个 disabled 按钮只会让使用者以为点了没反应。等功能做出来再加回来。 */}
            {modelName && (
              <span className="text-[12px] px-2 py-1 rounded-lg truncate" style={{ color: 'var(--fg-muted)' }} title={modelName}>
                {modelName}
              </span>
            )}

            <span className="ml-auto" />

            {sending ? (
              <button
                type="button"
                onClick={onStop}
                aria-label="停止生成"
                className="w-[32px] h-[32px] rounded-full flex items-center justify-center shrink-0"
                style={{ background: 'var(--danger)', color: 'var(--color-destructive-foreground)' }}
              >
                {ICON_STOP}
              </button>
            ) : (
              <button
                type="button"
                onClick={send}
                disabled={!canSend}
                aria-label="发送"
                className="w-[32px] h-[32px] rounded-full flex items-center justify-center shrink-0 transition-opacity disabled:opacity-35"
                style={{ background: 'var(--accent)', color: 'var(--accent-fg)' }}
              >
                {ICON_SEND}
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  )
}
