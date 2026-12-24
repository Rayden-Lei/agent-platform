import type { ReactNode } from 'react'
import { cn } from 'cn'

// 面板：页面上一块有标题的内容区（工作台各分区、图表、明细表的外壳）。
// 标题字号、内边距与边线只在这里定义一次，页面不再各写一份 rounded-xl border bg-card。
interface Props {
  title?: ReactNode
  /** 标题旁的灰色小字：口径、时间范围 */
  subtitle?: ReactNode
  extra?: ReactNode
  /** 内容直接贴边（表格、行列表）；默认有内边距 */
  flush?: boolean
  className?: string
  bodyClassName?: string
  children: ReactNode
}

export default function Panel({ title, subtitle, extra, flush = false, className, bodyClassName, children }: Props) {
  return (
    <section className={cn('flex min-w-0 flex-col overflow-hidden rounded-xl border border-border bg-card shadow-[var(--shadow-card)]', className)}>
      {(title || extra) && (
        <div className={cn('flex min-h-11 shrink-0 flex-wrap items-center justify-between gap-x-3 gap-y-1 px-4 py-2', flush && 'border-b border-border')}>
          <div className="flex min-w-0 items-baseline gap-2">
            <h3 className="m-0 truncate text-[13.5px] font-semibold text-foreground">{title}</h3>
            {subtitle && <span className="truncate text-[12px] text-muted-foreground">{subtitle}</span>}
          </div>
          {extra}
        </div>
      )}
      <div className={cn('min-h-0 flex-1', !flush && (title || extra ? 'px-4 pt-1 pb-4' : 'p-4'), bodyClassName)}>{children}</div>
    </section>
  )
}
