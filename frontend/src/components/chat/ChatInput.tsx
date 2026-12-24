import { useRef, useState, type ReactNode } from 'react'
import type { ChatAttachment } from '../../api'
import AttachButton from './AttachButton'
import { DraftAttachmentChips } from './AttachmentChips'
import type { AttachmentDraft } from './useAttachmentDraft'

// 输入坞：圆角浮岛 + 底部工具行（模型 / 思考强度 / 发送）。
// Enter 发送、Shift+Enter 换行；发送中切换为停止。maxLength 与后端 CHAT_MESSAGE_MAX_CHARS 对齐只是体验，
// 超长的权威拒绝在后端（422）。移动端底部叠加安全区（docs/15 CH-14）。
// 输入法组合中按回车是在确认候选词，不发送——rc-textarea 不判断组合态，此前用拼音按回车会发半截拼音。
//
// 形态（2026-12-14 移动端重做）：
// - 有 tools（模型 / 思考强度）时，桌面与移动端都是两行一体坞：输入在上，工具 + 发送在下。
//   之前移动端把胶囊挪到坞外单独一行，胶囊游离在消息与输入框之间，像漏排的标签。
// - 移动端没有 tools（智能体对话、分享页）时是单行：输入 + 发送，高度接近原生聊天输入条。
// - 移动端字号 16px：低于 16px 时 iOS Safari 聚焦输入框会把整页放大，退出后还得手动缩回。
interface Props {
  disabled?: boolean
  sending: boolean
  /** 待发送的文件（docs/15 CH-13）；不传就没有回形针，也不接管粘贴 */
  attachments?: AttachmentDraft
  onSend: (text: string, attachments?: ChatAttachment[]) => void
  onStop: () => void
  compact?: boolean
  placeholder?: string
  maxLength?: number
  modelName?: string
  /** 工具行左侧的自定义控件（模型选择器 / 思考强度）；不传时退回只显示模型名的旧形态 */
  tools?: ReactNode
}

const ICON_SEND = (
  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
    <path d="M12 19V5M5 12l7-7 7 7" />
  </svg>
)
const ICON_STOP = (
  <svg width="12" height="12" viewBox="0 0 24 24" fill="currentColor"><rect x="6" y="6" width="12" height="12" rx="2" /></svg>
)

export default function ChatInput({ disabled, sending, attachments, onSend, onStop, compact, placeholder, maxLength, modelName, tools }: Props) {
  const [text, setText] = useState('')
  const [focused, setFocused] = useState(false)

  const areaRef = useRef<HTMLTextAreaElement>(null)

  // 文件还在读取时先不让发：发出去的那条会缺这个文件，使用者却以为带上了
  const canSend = !!text.trim() && !sending && !disabled && !attachments?.uploading
  const send = () => {
    if (!canSend) return
    onSend(text.trim(), attachments?.take())
    setText('')
    // 发送后回到一行高度
    if (areaRef.current) areaRef.current.style.height = 'auto'
  }

  const singleRow = compact && !tools
  const padX = compact ? 12 : 24
  // 行高与自动增高上限：移动端 24px 行高最多 5 行；单行形态上下各留 6px，让一行文字与 36px 的发送按钮等高
  const lineHeight = compact ? 24 : 22
  const padY = singleRow ? 6 : 0
  const maxHeight = compact ? 5 * lineHeight + padY * 2 : 6 * 22 + 16
  const sendSize = compact ? 'size-9' : 'size-8'

  const sendButton = sending ? (
    <button
      type="button"
      onClick={onStop}
      aria-label="停止生成"
      className={`send-btn shrink-0 rounded-full flex items-center justify-center transition-all duration-150 hover:scale-105 ${sendSize}`}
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
      // 底色走 bg-primary（= --accent）而不是行内样式：移动端的禁用态要在 styles.css 里换成中性灰，行内样式压不住
      className={`send-btn shrink-0 rounded-full flex items-center justify-center bg-primary text-primary-foreground transition-all duration-150 hover:scale-105 disabled:opacity-30 disabled:hover:scale-100 ${sendSize}`}
    >
      {ICON_SEND}
    </button>
  )

  const attachButton = attachments && <AttachButton draft={attachments} disabled={disabled} compact={compact} />

  const textarea = (
    <textarea
      ref={areaRef}
      value={text}
      disabled={disabled}
      onFocus={() => setFocused(true)}
      onBlur={() => setFocused(false)}
      onChange={(e) => {
        setText(e.target.value)
        const el = e.target
        el.style.height = 'auto'
        el.style.height = `${Math.min(el.scrollHeight, maxHeight)}px`
      }}
      onKeyDown={(e) => {
        if (e.nativeEvent.isComposing || e.keyCode === 229) return
        if (e.key === 'Enter' && !e.shiftKey) {
          e.preventDefault()
          send()
        }
      }}
      onPaste={(e) => {
        // 从访达 / 资源管理器复制的文件可以直接粘贴；粘贴文字（含从表格里复制的）走默认行为
        const files = Array.from(e.clipboardData.files)
        if (!attachments || !files.length || e.clipboardData.types.includes('text/plain')) return
        e.preventDefault()
        attachments.add(files)
      }}
      placeholder={placeholder ??(disabled ? '请先选择已发布的智能体' : compact ? '输入消息' : '输入消息，Enter 发送，Shift+Enter 换行')}
      maxLength={maxLength}
      rows={1}
      // 回车就是发送：让手机键盘的回车键直接显示成"发送"
      enterKeyHint="send"
      className={`block min-w-0 flex-1 w-full resize-none bg-transparent outline-none ${compact ? 'text-[16px]' : 'text-[14px]'}`}
      style={{ color: 'var(--fg)', lineHeight: `${lineHeight}px`, maxHeight, minHeight: lineHeight, paddingTop: padY, paddingBottom: padY }}
    />
  )

  return (
    <div
      className="chat-input-bar shrink-0"
      style={{
        paddingTop: compact ? 6 : 10,
        paddingLeft: padX,
        paddingRight: padX,
        paddingBottom: `calc(${compact ? 10 : 14}px + env(safe-area-inset-bottom))`,
      }}
    >
      <div className="mx-auto w-full" style={{ maxWidth: compact ? '100%' : 760 }}>
        <div
          className="chat-dock relative w-full transition-[border-color,box-shadow] duration-150"
          style={{
            borderRadius: compact ? 22 : 20,
            // 输入坞不用液态玻璃：玻璃层的方形底色会盖住容器圆角，四角变方（2026-12-14 实测）。
            // 实色白底 + 1px 边框 + 聚焦光圈已经足够，也更接近 Codex 的输入坞质感。
            background: 'var(--bg-elev)',
            border: `1px solid ${focused ? 'var(--accent)' : 'var(--border-strong)'}`,
            boxShadow: compact
              ? (focused ? '0 0 0 3px var(--accent-soft), var(--shadow)' : 'var(--shadow)')
              : (focused ? '0 0 0 3px var(--accent-soft), 0 8px 24px rgba(15, 23, 42, 0.06)' : '0 2px 10px rgba(15, 23, 42, 0.04)'),
          }}
        >
          {singleRow ? (
            <div style={{ padding: attachments ? '6px' : '6px 6px 6px 16px' }}>
              {attachments && attachments.items.length > 0 && (
                <div className="px-1 pt-1"><DraftAttachmentChips items={attachments.items} onRemove={attachments.remove} /></div>
              )}
              <div className={`flex items-end ${attachments ? 'gap-1' : 'gap-2'}`}>
                {attachButton}
                {textarea}
                {sendButton}
              </div>
            </div>
          ) : (
            <div style={{ padding: compact ? '12px 8px 8px 10px' : '11px 13px 7px' }}>
              {attachments && <DraftAttachmentChips items={attachments.items} onRemove={attachments.remove} />}
              {/* 移动端输入文字比工具胶囊再往里缩 6px：胶囊有自己的圆角内边距，文字与胶囊里的字才在视觉上对齐 */}
              <div style={{ paddingLeft: compact ? 6 : 0 }}>{textarea}</div>
              <div className={`flex items-center ${compact ? 'mt-2 gap-2' : 'mt-1 min-h-7 gap-1.5'}`}>
                <div className={`flex min-w-0 flex-1 items-center gap-1.5 ${attachments ? '-ml-2' : ''}`}>
                  {attachButton}
                  {tools ?? (modelName && (
                    <span className="truncate rounded-full px-2 py-1 text-[12px]" style={{ color: 'var(--fg-muted)' }} title={modelName}>
                      {modelName}
                    </span>
                  ))}
                </div>
                {sendButton}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
