import type { ReactNode } from 'react'
import { cn } from 'cn'
import Badge from '../ui/Badge'

// 系统状态卡片骨架：标题 + 语义状态标签 + 若干"标签 / 值"行 + 降级原因。
// 标签只用三种口径（正常 / 降级 / 未配置），颜色走 ui/Badge 的语义色，页面里不写色值。
export type StatusTone = 'ok' | 'degraded' | 'unconfigured'

const TONE: Record<StatusTone, { label: string; tone: 'success' | 'warning' | 'neutral' }> = {
  ok: { label: '正常', tone: 'success' },
  degraded: { label: '降级', tone: 'warning' },
  unconfigured: { label: '未配置', tone: 'neutral' },
}

interface Props {
  title: ReactNode
  tone: StatusTone
  messages?: string[]
  className?: string
  children?: ReactNode
}

export default function StatusCard({ title, tone, messages = [], className, children }: Props) {
  return (
    <section className={cn('flex flex-col gap-2 rounded-xl border border-border bg-card p-4', className)}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="m-0 text-[13.5px] font-semibold text-foreground">{title}</h3>
        <Badge tone={TONE[tone].tone}>{TONE[tone].label}</Badge>
      </div>
      {children && <dl className="m-0 flex flex-col gap-1.5">{children}</dl>}
      {messages.map((message, i) => (
        <p key={i} className="m-0 break-words text-[12.5px] leading-relaxed" style={{ color: 'var(--warning)' }}>
          {message}
        </p>
      ))}
    </section>
  )
}

// 卡片里的一行：左侧标签、右侧值（允许换行，长错误原因不撑破卡片）。
export function StatusRow({ label, children }: { label: ReactNode; children: ReactNode }) {
  return (
    <div className="flex items-start justify-between gap-3">
      <dt className="shrink-0 text-[12.5px] text-muted-foreground">{label}</dt>
      <dd className="m-0 min-w-0 break-words text-right text-[13px] text-foreground">{children}</dd>
    </div>
  )
}
