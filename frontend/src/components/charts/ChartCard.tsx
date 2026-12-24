import { Suspense, type ReactNode } from 'react'
import { Skeleton } from '@/components/shadcn/skeleton'
import EmptyState from '../common/EmptyState'
import ErrorState from '../common/ErrorState'
import Panel from '../ui/Panel'
import { CHART_HEIGHT } from './theme'

// 图表面板：标题 + 右上角操作（区间切换等）+ 固定高度容器 + 三态（加载 / 错误 / 空）+ 懒加载兜底。
interface Props {
  title: ReactNode
  /** 标题旁的灰色小字说明（如「近 7 天合计」），与标题同一行 */
  subtitle?: ReactNode
  extra?: ReactNode
  height?: number
  loading?: boolean
  error?: string | null
  onRetry?: () => void
  empty?: boolean
  emptyText?: ReactNode
  className?: string
  children: ReactNode
}

// 加载占位：几行骨架，高度接近图表容器，图表出来时不跳版
function ChartSkeleton() {
  return (
    <div className="flex h-full flex-col justify-between gap-2">
      {[0, 1, 2, 3, 4].map((i) => <Skeleton key={i} className="h-4 w-full" />)}
    </div>
  )
}

export default function ChartCard({ title, subtitle, extra, height = CHART_HEIGHT, loading, error, onRetry, empty, emptyText = '暂无数据', className, children }: Props) {
  let body: ReactNode
  if (loading) body = <ChartSkeleton />
  else if (error) body = <ErrorState compact message={error} onRetry={onRetry} />
  else if (empty) body = <div className="flex h-full items-center justify-center"><EmptyState description={emptyText} /></div>
  else body = <Suspense fallback={<ChartSkeleton />}>{children}</Suspense>

  return (
    <Panel title={title} subtitle={subtitle} extra={extra} className={className}>
      <div style={{ height }}>{body}</div>
    </Panel>
  )
}
