import { useLayoutEffect, useRef, useState, type KeyboardEvent } from 'react'
import { Copy, Pencil } from 'lucide-react'
import Button from '../ui/Button'
import { MessageAttachments } from './AttachmentChips'
import type { Msg } from './types'
import { copyText } from '../../utils/clipboard'
import { fromNow } from '../../utils/time'

// 用户消息：右对齐气泡 + 时间 + 操作（复制 / 编辑，docs/15 CH-06）。
// 编辑在气泡原位展开成输入框，发送后从这句重新回答：这句和之后的对话在服务端打失效标记（D-23 线性失效，不做分支），
// 所以输入框下方要明说"之后的对话会被替换"，免得使用者以为只是改个错字。
// 操作的显隐在 styles.css（.user-message-actions）：能悬停的设备上悬停或键盘聚焦才出现，触屏常显。
interface Props {
  msg: Msg
  isMobile: boolean
  /** 工作台版（对话页）：浅底气泡；默认版（调试面板、分享页）：主题色实底 */
  plain?: boolean
  maxLength?: number
  /** 编辑后重答；不传（不允许编辑、正在生成、消息还没落库）就不显示"编辑" */
  onEdit?: (text: string) => void
}

// 编辑框自动增高的上限：超过这个高度在框内滚动，不把整列消息撑走
const EDIT_MAX_HEIGHT = 240

export default function UserMessage({ msg, isMobile, plain, maxLength, onEdit }: Props) {
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState('')
  const areaRef = useRef<HTMLTextAreaElement>(null)
  // 手机工作台：助手回答直接排版不套框，用户气泡改用主题色浅底 —— 靠色相而不是靠灰框区分两方，
  // 长会话往回翻时每一轮提问都是一个醒目的锚点
  const mobilePlain = plain && isMobile
  const maxWidth = mobilePlain ? '86%' : (isMobile ? '90%' : '76%')

  // 打开时聚焦并把光标放到末尾；内容变化时按内容高度增高
  useLayoutEffect(() => {
    const el = areaRef.current
    if (!editing || !el) return
    el.style.height = 'auto'
    el.style.height = `${Math.min(el.scrollHeight, EDIT_MAX_HEIGHT)}px`
  }, [editing, draft])
  useLayoutEffect(() => {
    const el = areaRef.current
    if (!editing || !el) return
    el.focus()
    el.setSelectionRange(el.value.length, el.value.length)
  }, [editing])

  const trimmed = draft.trim()
  // 没改动不让发：重答同一句话请用最后一条回答上的"重新生成"，这里误点一下就会把后面的对话全替换掉
  const canSubmit = !!onEdit && !!trimmed && trimmed !== msg.content.trim() && (!maxLength || trimmed.length <= maxLength)
  const open = () => { setDraft(msg.content); setEditing(true) }
  const cancel = () => setEditing(false)
  const submit = () => {
    if (!canSubmit || !onEdit) return
    setEditing(false)
    onEdit(trimmed)
  }
  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Escape') { e.preventDefault(); cancel(); return }
    // 与输入坞同一口径：桌面 Enter 发送、Shift+Enter 换行；输入法组合态（isComposing / 229）回车只是确认候选词。
    // 手机没有 Shift，回车留给换行，点"发送"提交
    if (e.key === 'Enter' && !e.shiftKey && !isMobile && !e.nativeEvent.isComposing && e.keyCode !== 229) {
      e.preventDefault()
      submit()
    }
  }

  if (editing) {
    return (
      <div className="flex shrink-0 flex-col items-end">
        <div
          className="flex w-full flex-col gap-2 rounded-2xl p-3"
          style={{ maxWidth: isMobile ? '100%' : '76%', background: 'var(--bg-elev)', border: '1px solid var(--border-strong)', boxShadow: 'var(--shadow-card)' }}
        >
          <textarea
            ref={areaRef}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={onKeyDown}
            maxLength={maxLength}
            rows={1}
            aria-label="编辑这条问题"
            className="w-full resize-none bg-transparent leading-[1.65] outline-none text-[16px] md:text-[14px]"
            style={{ color: 'var(--fg)', maxHeight: EDIT_MAX_HEIGHT }}
          />
          <div className="flex flex-wrap items-center justify-end gap-2">
            <span className="mr-auto text-[11.5px]" style={{ color: 'var(--fg-subtle)' }}>从这句重新回答，之后的对话会被替换</span>
            <Button size="sm" variant="ghost" onClick={cancel}>取消</Button>
            <Button size="sm" variant="primary" onClick={submit} disabled={!canSubmit}>发送</Button>
          </div>
        </div>
      </div>
    )
  }

  return (
    <div className="user-message flex shrink-0 flex-col items-end gap-1">
      <MessageAttachments items={msg.attachments} />
      <div
        className={`whitespace-pre-wrap ${mobilePlain ? 'text-[15px] leading-[1.65]' : 'text-[14px] leading-[1.75]'}`}
        style={{
          maxWidth,
          padding: '10px 14px',
          borderRadius: mobilePlain ? '20px 20px 6px 20px' : (plain ? '18px 18px 4px 18px' : '16px 16px 4px 16px'),
          background: mobilePlain
            ? 'color-mix(in srgb, var(--accent) 9%, var(--bg-elev))'
            : (plain ? 'color-mix(in srgb, var(--fg) 5.5%, var(--bg-elev))' : 'var(--accent)'),
          color: plain ? 'var(--fg)' : 'var(--accent-fg)',
          boxShadow: plain ? 'none' : 'var(--shadow-card)',
        }}
      >
        {msg.content}
      </div>
      <div className="flex items-center gap-1 text-[11px]" style={{ color: 'var(--fg-subtle)' }}>
        <span className="user-message-actions inline-flex items-center gap-0.5">
          <button type="button" title="复制" aria-label="复制这条问题" onClick={() => copyText(msg.content)}
            className="inline-flex size-6 items-center justify-center rounded-md transition-colors hover:bg-accent">
            <Copy className="size-3.5" aria-hidden="true" />
          </button>
          {onEdit && (
            <button type="button" title="编辑" aria-label="编辑这条问题" onClick={open}
              className="inline-flex size-6 items-center justify-center rounded-md transition-colors hover:bg-accent">
              <Pencil className="size-3.5" aria-hidden="true" />
            </button>
          )}
        </span>
        {msg.createdAt && <span>{fromNow(msg.createdAt)}</span>}
      </div>
    </div>
  )
}
