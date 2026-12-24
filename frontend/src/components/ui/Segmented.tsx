import type { ReactNode } from 'react'

// 分段切换：两三个互斥的小选项（近 7 / 30 天、全站 / 我创建的）。选项多或要换整块内容时用页签。
interface Props<T extends string | number> {
  value: T
  options: { value: T; label: ReactNode }[]
  onChange: (value: T) => void
  'aria-label': string
}

export default function Segmented<T extends string | number>({ value, options, onChange, 'aria-label': ariaLabel }: Props<T>) {
  return (
    <div role="group" aria-label={ariaLabel} className="inline-flex shrink-0 items-center rounded-lg bg-secondary p-0.5">
      {options.map((o) => {
        const active = o.value === value
        return (
          <button
            key={o.value}
            type="button"
            aria-pressed={active}
            onClick={() => onChange(o.value)}
            className={`h-6 rounded-md px-2.5 text-[12.5px] whitespace-nowrap transition-colors ${active ? 'bg-card font-medium text-foreground shadow-[var(--shadow-card)]' : 'text-muted-foreground hover:text-foreground'}`}
          >
            {o.label}
          </button>
        )
      })}
    </div>
  )
}
