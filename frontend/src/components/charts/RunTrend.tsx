import type { DailyRunStat } from '../../api'
import { compactNumber, formatNumber } from '../../utils/format'
import StackedBar from './StackedBar'
import { RUN_STATUS_SERIES, STATUS_SERIES_LABEL, useChartTheme } from './theme'

// 每日运行数（按状态堆叠）：工作台与智能体 / 工作流的统计页共用。图例自己画，带上区间合计，不用再配一张环图。
interface Props {
  daily: DailyRunStat[]
  /** 含图例的总高度 */
  height: number
}

const LEGEND_HEIGHT = 28

export default function RunTrend({ daily, height }: Props) {
  const theme = useChartTheme()
  // 区间内一次都没出现的状态不进图例，也不占序列
  const series = RUN_STATUS_SERIES.map((s) => ({ key: s, total: daily.reduce((sum, d) => sum + Number(d[s] ?? 0), 0) })).filter((s) => s.total > 0)
  const points = daily.flatMap((d) => series.map((s) => ({ x: d.date.slice(5), value: Number(d[s.key] ?? 0), series: STATUS_SERIES_LABEL[s.key] })))
  return (
    <>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 overflow-hidden text-[12px] text-muted-foreground" style={{ height: LEGEND_HEIGHT }}>
        {series.map((s) => (
          <span key={s.key} className="inline-flex items-center gap-1.5">
            <span className="size-2 rounded-[3px]" style={{ background: theme.status[s.key] }} aria-hidden="true" />
            {STATUS_SERIES_LABEL[s.key]}
            <span className="tabular-nums text-foreground">{formatNumber(s.total)}</span>
          </span>
        ))}
      </div>
      <StackedBar data={points} height={height - LEGEND_HEIGHT} statusSeries legend={false} yFormatter={compactNumber} />
    </>
  )
}
