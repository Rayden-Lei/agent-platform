import type { ReactNode } from 'react'

// 详情抽屉里的「近期用量」：标题 + 近 7 / 30 天切换 + 内容卡片（API Key 与工具共用）。
// error / empty 二选一代替内容；都没有且 children 为空时显示加载中，三种状态不会同时出现。
export const USAGE_WINDOWS = [7, 30] as const

interface Props {
  days: number
  onDaysChange: (days: number) => void
  error?: string | null
  empty?: string | null
  children?: ReactNode
}

export default function UsagePanel({ days, onDaysChange, error, empty, children }: Props) {
  return (
    <section className="flex flex-col gap-2">
      <div className="flex items-center justify-between">
        <h3 className="m-0 text-[13px] font-semibold text-foreground">近期用量</h3>
        <span className="inline-flex gap-1">
          {USAGE_WINDOWS.map((d) => (
            <button
              key={d}
              type="button"
              aria-pressed={d === days}
              onClick={() => onDaysChange(d)}
              className={`rounded-md px-2 py-0.5 text-[12px] ${d === days ? 'bg-secondary font-medium text-foreground' : 'text-muted-foreground hover:text-foreground'}`}
            >
              近 {d} 天
            </button>
          ))}
        </span>
      </div>
      <div className="rounded-lg border border-border bg-card p-3.5">
        {error ? <p className="m-0 text-[13px] text-destructive">{error}</p>
          : empty ? <p className="m-0 text-[13px] text-muted-foreground">{empty}</p>
            : children || <p className="m-0 text-[13px] text-muted-foreground">加载中…</p>}
      </div>
    </section>
  )
}

export function UsageMetric({ label, value, hint }: { label: string; value: string; hint?: ReactNode }) {
  return (
    <div>
      <div className="text-[12px] text-muted-foreground">{label}</div>
      <div className="mt-0.5 text-[15px] font-semibold text-foreground">{value}</div>
      {hint && <div className="mt-0.5 text-[12px] text-muted-foreground">{hint}</div>}
    </div>
  )
}
