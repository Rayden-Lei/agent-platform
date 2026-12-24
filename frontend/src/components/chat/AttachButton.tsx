import { useRef } from 'react'
import { Paperclip } from 'lucide-react'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/shadcn/tooltip'
import type { AttachmentDraft } from './useAttachmentDraft'

// 输入条上的回形针（docs/15 CH-13）：选文件即上传。可选类型、个数上限都来自服务端的上传策略。
export default function AttachButton({ draft, disabled, compact }: { draft: AttachmentDraft; disabled?: boolean; compact?: boolean }) {
  const inputRef = useRef<HTMLInputElement>(null)
  const { policy, room, add } = draft
  const blocked = disabled || !policy || room === 0
  const tip = !policy ? '上传设置没有加载出来，刷新页面再试'
    : room === 0 ? `每条消息最多带 ${policy.max_count} 个文件`
      : `上传文件：${policy.extensions.join('、')}，单个不超过 ${policy.max_mb} MB`
  return (
    <>
      <input
        ref={inputRef}
        type="file"
        multiple
        hidden
        accept={policy?.extensions.map((ext) => `.${ext}`).join(',')}
        onChange={(e) => {
          add(Array.from(e.target.files ?? []))
          e.target.value = '' // 清空后再选同一个文件才会触发 change
        }}
      />
      <Tooltip>
        <TooltipTrigger asChild>
          {/* 不可点时仍要能悬停看到原因，所以用 aria-disabled 而不是 disabled */}
          <button
            type="button"
            aria-label="上传文件"
            aria-disabled={blocked}
            onClick={() => { if (!blocked) inputRef.current?.click() }}
            className={`inline-flex shrink-0 items-center justify-center rounded-full text-muted-foreground outline-none transition-colors focus-visible:ring-[3px] focus-visible:ring-ring/50 ${compact ? 'size-9' : 'size-8'} ${blocked ? 'cursor-not-allowed opacity-45' : 'hover:bg-accent hover:text-foreground'}`}
          >
            <Paperclip className="size-4" aria-hidden="true" />
          </button>
        </TooltipTrigger>
        <TooltipContent>{tip}</TooltipContent>
      </Tooltip>
    </>
  )
}
