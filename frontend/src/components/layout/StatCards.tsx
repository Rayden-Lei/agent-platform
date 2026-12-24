import type { ReactNode } from 'react'
import { ArrowDown, ArrowUp } from 'lucide-react'
import { Skeleton } from '@/components/shadcn/skeleton'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/shadcn/tooltip'
import { formatPercent } from '../../utils/format'

// 指标条：一块面板里用细线分格，不再是一排带阴影的小卡片（六张卡片各占一圈边框和间距，数字反而不显眼）。
// 可选环比、副值与说明；可点的格子是真按钮（能 Tab 到）。加载中显示骨架，不显示 0。
export interface StatCardItem {
  key: string
  title: ReactNode
  value: ReactNode
  /** 数值下面的小字：拆分明细、口径补充 */
  sub?: ReactNode
  icon?: ReactNode
  hint?: ReactNode
  /** 需要引起注意的数值（今日失败 > 0），其余一律用正文色，避免满屏彩色数字 */
  danger?: boolean
  delta?: number | null // 环比，null = 昨日没有数据、无法比较
  /** 环比往哪边走是好事；不填则中性显示。失败数下降是好事，不能跟着"跌 = 红"走 */
  goodWhen?: 'up' | 'down'
  onClick?: () => void
}
interface Props {
  items: StatCardItem[]
  loading?: boolean
  cols?: 3 | 4 | 6 | 7 | 8
}

const GRID: Record<number, string> = {
  3: 'grid-cols-2 md:grid-cols-3',
  4: 'grid-cols-2 md:grid-cols-4',
  6: 'grid-cols-2 md:grid-cols-3 xl:grid-cols-6',
  7: 'grid-cols-2 md:grid-cols-4 xl:grid-cols-7',
  8: 'grid-cols-2 md:grid-cols-4 xl:grid-cols-8',
}

function Delta({ value, goodWhen }: { value: number | null; goodWhen?: 'up' | 'down' }) {
  if (value === null) return <span className="text-muted-foreground">较昨日 -</span>
  if (value === 0) return <span className="text-muted-foreground">与昨日持平</span>
  const good = goodWhen && (goodWhen === 'up') === (value > 0)
  const color = !goodWhen ? 'var(--fg-muted)' : good ? 'var(--success)' : 'var(--danger)'
  return (
    <span className="inline-flex items-center gap-0.5" style={{ color }}>
      {value > 0 ? <ArrowUp className="size-3" aria-label="上升" /> : <ArrowDown className="size-3" aria-label="下降" />}
      {formatPercent(Math.abs(value))}
      <span className="ml-0.5 text-muted-foreground">较昨日</span>
    </span>
  )
}

export default function StatCards({ items, loading, cols = 4 }: Props) {
  return (
    <div className="overflow-hidden rounded-xl border border-border bg-card shadow-[var(--shadow-card)]">
      {/* 每格画右、下两条线，再用负外边距把最外圈的线推出面板：换行后格数不满也不会露出多余的底色 */}
      <div className={`-mr-px -mb-px grid ${GRID[cols] ?? GRID[4]}`}>
        {items.map((item) => {
          const body = loading ? (
            <span className="flex flex-col gap-2 py-0.5">
              <Skeleton className="h-3 w-16" />
              <Skeleton className="h-5 w-20" />
            </span>
          ) : (
            <>
              <span className="flex items-center gap-1.5 text-[12.5px] text-muted-foreground [&_svg]:size-3.5 [&_svg]:shrink-0">
                {item.icon}
                <span className="truncate">{item.title}</span>
              </span>
              <span className="mt-0.5 block truncate text-[20px] font-semibold leading-7 tabular-nums" style={{ color: item.danger ? 'var(--danger)' : 'var(--fg)' }}>
                {item.value}
              </span>
              {(item.sub || item.delta !== undefined) && (
                <span className="block truncate text-[12px] leading-5 text-muted-foreground">
                  {item.delta !== undefined ? <Delta value={item.delta} goodWhen={item.goodWhen} /> : item.sub}
                </span>
              )}
            </>
          )
          const cls = 'block h-full w-full min-w-0 border-r border-b border-border px-4 py-3 text-left'
          const cell = item.onClick
            ? <button type="button" onClick={item.onClick} className={`${cls} transition-colors hover:bg-accent/60 focus-visible:relative focus-visible:z-[1] focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring`}>{body}</button>
            : <div className={cls}>{body}</div>
          return item.hint ? (
            <Tooltip key={item.key}>
              <TooltipTrigger asChild>{cell}</TooltipTrigger>
              <TooltipContent>{item.hint}</TooltipContent>
            </Tooltip>
          ) : <div key={item.key} className="min-w-0">{cell}</div>
        })}
      </div>
    </div>
  )
}
