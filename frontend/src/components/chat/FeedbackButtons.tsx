import { useState } from 'react'
import type { MessageFeedback } from '../../api'
import { FEEDBACK_REASONS } from '../../constants/feedback'
import type { FeedbackPayload } from './types'
import { Popover, PopoverContent, PopoverTrigger } from '../shadcn/popover'

// 助手回答的赞 / 踩（docs/15 CH-09）：只有登录对话页传 onSubmit 才渲染，分享页与装配页调试不受影响。
// 再点已选中的同一按钮即清除（DELETE）；点踩弹出原因多选 + 补充说明（≤500）。
// 原因弹层用 Radix 的 Portal 渲染：消息流是 overflow-auto 的滚动容器，手写的 absolute 弹层
// 在靠上的消息上会被裁掉。
interface Props {
  value?: MessageFeedback | null
  disabled?: boolean
  onSubmit: (payload: FeedbackPayload) => void
  onClear: () => void
}

const LIKE_ICON = <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"><path d="M7 10v11H4a1 1 0 01-1-1v-9a1 1 0 011-1h3zm0 0l4-7a2 2 0 012-2c1 0 2 .8 2 2v5h5a2 2 0 012 2.3l-1.2 7A2 2 0 0118.8 21H7" /></svg>
const DISLIKE_ICON = <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"><path d="M17 14V3h3a1 1 0 011 1v9a1 1 0 01-1 1h-3zm0 0l-4 7a2 2 0 01-2 2c-1 0-2-.8-2-2v-5H4a2 2 0 01-2-2.3l1.2-7A2 2 0 015.2 3H17" /></svg>

export default function FeedbackButtons({ value, disabled, onSubmit, onClear }: Props) {
  const [open, setOpen] = useState(false)
  const [reasons, setReasons] = useState<string[]>([])
  const [comment, setComment] = useState('')

  const liked = value?.rating === 'like'
  const disliked = value?.rating === 'dislike'

  const clickLike = () => {
    if (disabled) return
    if (liked) onClear()
    else onSubmit({ rating: 'like', reasons: [] })
  }
  const submit = () => {
    if (disabled) return
    onSubmit({ rating: 'dislike', reasons, comment: comment.trim() || undefined })
    setOpen(false)
  }

  const buttonClass = 'inline-flex h-6 min-w-6 items-center justify-center gap-1 rounded-md px-1.5 text-[12px] transition-colors hover:bg-accent disabled:opacity-50'

  return (
    <span className="inline-flex items-center gap-0.5">
      <button
        type="button" title={liked ? '取消赞' : '有帮助'} aria-label={liked ? '取消赞' : '赞'} aria-pressed={liked}
        onClick={clickLike} disabled={disabled} className={buttonClass}
        style={{ color: liked ? 'var(--accent)' : 'var(--fg-muted)' }}
      >
        {LIKE_ICON}
      </button>
      <Popover
        open={open}
        onOpenChange={(next) => {
          setOpen(next)
          // 每次打开都从空白开始：上一次填的原因不应带到下一次
          if (next) { setReasons([]); setComment('') }
        }}
      >
        <PopoverTrigger asChild>
          <button
            type="button" title={disliked ? '取消踩' : '没帮助'} aria-label={disliked ? '取消踩' : '踩'} aria-pressed={disliked}
            // 已点踩时再点一次是"清除"，不该弹出原因框 —— preventDefault 让 Radix 不要切换展开状态
            onClick={(e) => {
              if (disabled) { e.preventDefault(); return }
              if (disliked) { e.preventDefault(); onClear() }
            }}
            disabled={disabled} className={buttonClass}
            style={{ color: disliked ? 'var(--danger, #DC2626)' : 'var(--fg-muted)' }}
          >
            {DISLIKE_ICON}
          </button>
        </PopoverTrigger>
        <PopoverContent align="start" side="top" sideOffset={6} className="w-72 p-3 text-left text-[12.5px]">
          <p className="m-0 mb-2 font-medium" style={{ color: 'var(--fg)' }}>哪里不满意？</p>
          <div className="mb-2 flex flex-wrap gap-1.5">
            {FEEDBACK_REASONS.dislike.map((r) => {
              const checked = reasons.includes(r.value)
              return (
                <button
                  key={r.value} type="button" aria-pressed={checked}
                  onClick={() => setReasons((prev) => (checked ? prev.filter((v) => v !== r.value) : [...prev, r.value]))}
                  className="rounded-full px-2 py-0.5 text-[12px] transition-colors"
                  style={{
                    background: checked ? 'var(--accent-soft)' : 'var(--bg-soft-2)',
                    color: checked ? 'var(--accent)' : 'var(--fg-muted)',
                    border: '1px solid ' + (checked ? 'var(--accent)' : 'var(--border)'),
                  }}
                >
                  {r.label}
                </button>
              )
            })}
          </div>
          <textarea
            value={comment}
            onChange={(e) => setComment(e.target.value)}
            maxLength={500}
            rows={2}
            placeholder="补充说明（选填，最多 500 字）"
            className="box-border w-full resize-none rounded-lg px-2 py-1.5 text-[12.5px] outline-none"
            style={{ background: 'var(--bg-soft-2)', border: '1px solid var(--border)', color: 'var(--fg)' }}
          />
          <div className="mt-2 flex items-center justify-end gap-1.5">
            <button type="button" onClick={() => setOpen(false)} className="h-7 rounded-md px-2 text-[12px]" style={{ color: 'var(--fg-muted)' }}>取消</button>
            <button
              type="button" onClick={submit} disabled={disabled}
              className="h-7 rounded-md px-2.5 text-[12px] font-medium disabled:opacity-50"
              style={{ background: 'var(--accent)', color: 'var(--accent-fg)' }}
            >
              提交
            </button>
          </div>
        </PopoverContent>
      </Popover>
    </span>
  )
}
