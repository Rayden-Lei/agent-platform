import type { DailyRunStat } from '../../api'
import ChartCard from '../charts/ChartCard'
import RunTrend from '../charts/RunTrend'
import Segmented from '../ui/Segmented'

// 运行趋势：每日运行数按状态堆叠；区间切换 7 / 30 天，同时作用于下面的用量与消耗。
const RANGES = [{ value: 7, label: '近 7 天' }, { value: 30, label: '近 30 天' }]
const HEIGHT = 268

interface Props {
  daily: DailyRunStat[]
  days: number
  onDaysChange: (days: number) => void
  loading: boolean
  error?: string | null
  onRetry?: () => void
}

export default function TrendSection({ daily, days, onDaysChange, loading, error, onRetry }: Props) {
  return (
    <ChartCard
      title="运行趋势"
      extra={<Segmented aria-label="统计区间" value={days} options={RANGES} onChange={onDaysChange} />}
      loading={loading}
      error={error}
      onRetry={onRetry}
      empty={!daily.some((d) => d.total > 0)}
      emptyText="区间内没有运行记录"
      height={HEIGHT}
      className="h-full"
    >
      <RunTrend daily={daily} height={HEIGHT} />
    </ChartCard>
  )
}
