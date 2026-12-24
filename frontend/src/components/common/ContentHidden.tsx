import { Lock } from 'lucide-react'

// 看不了对话原文时的占位（docs/15 D-14）：开发者只能看自己发起的、和自己创建的智能体收到的对话。
// 后端把内容置空并带 content_hidden，这里说清"不是没有内容，是没有权限"，以及该找谁
export default function ContentHidden() {
  return (
    <div className="flex items-start gap-2.5 rounded-xl border border-dashed border-border bg-card px-4 py-3.5 text-[13px] leading-relaxed text-muted-foreground">
      <Lock className="mt-[3px] size-3.5 shrink-0" aria-hidden="true" />
      <span>对话内容只有管理员、发起人和智能体的创建者能看，其余信息照常显示。</span>
    </div>
  )
}
