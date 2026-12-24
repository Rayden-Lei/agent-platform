import { Skeleton } from '@/components/shadcn/skeleton'
import type { DailyRunStat, ModelUsageRow } from '../../api'
import ChartCard from '../charts/ChartCard'
import TrendLine from '../charts/TrendLine'
import ErrorState from '../common/ErrorState'
import Panel from '../ui/Panel'
import { compactNumber, formatNumber } from '../../utils/format'

// 消耗区：按天 Token 走势 + 按模型的消耗排行。
// 排行用手写的进度条而不是图表：通常只有两三个模型，条形图放在固定高度的容器里上下全是空白。
interface Props {
  models: ModelUsageRow[]
  daily: DailyRunStat[]
  days: number
  loading: boolean
  error?: string | null
  onRetry?: () => void
}

// 输入是主色、输出是同色的浅一档：两者是同一个量的两部分，不用两种不相干的颜色
const IN_COLOR = 'var(--accent)'
const OUT_COLOR = 'color-mix(in srgb, var(--accent) 45%, var(--bg-elev))'

function ModelRow({ model, max }: { model: ModelUsageRow; max: number }) {
  const inPct = model.total_tokens > 0 ? (model.prompt_tokens / model.total_tokens) * 100 : 0
  return (
    <li className="flex flex-col gap-1.5">
      <div className="flex items-baseline justify-between gap-3 text-[13px]">
        <span className="truncate text-foreground" title={model.name}>{model.name}</span>
        <span className="shrink-0 tabular-nums text-muted-foreground">{formatNumber(model.total_tokens)}</span>
      </div>
      <div className="h-1.5 w-full overflow-hidden rounded-full bg-secondary">
        <div className="flex h-full gap-px overflow-hidden rounded-full" style={{ width: `${(model.total_tokens / max) * 100}%` }}>
          <span style={{ width: `${inPct}%`, background: IN_COLOR }} title={`输入 ${formatNumber(model.prompt_tokens)}`} />
          <span style={{ width: `${100 - inPct}%`, background: OUT_COLOR }} title={`输出 ${formatNumber(model.completion_tokens)}`} />
        </div>
      </div>
    </li>
  )
}

export default function ConsumptionSection({ models, daily, days, loading, error, onRetry }: Props) {
  const top = models.filter((m) => m.total_tokens > 0).slice(0, 6)
  const max = Math.max(1, ...top.map((m) => m.total_tokens))
  const total = daily.reduce((sum, d) => sum + d.total_tokens, 0)

  return (
    <div className="grid gap-3 lg:grid-cols-3">
      <ChartCard
        className="lg:col-span-2"
        title="Token 消耗"
        subtitle={total > 0 ? `近 ${days} 天合计 ${formatNumber(total)}` : undefined}
        loading={loading}
        error={error}
        onRetry={onRetry}
        empty={total === 0}
        emptyText="区间内没有 Token 消耗"
        height={204}
      >
        <TrendLine data={daily.map((d) => ({ date: d.date.slice(5), value: d.total_tokens }))} height={204} area yFormatter={compactNumber} />
      </ChartCard>

      <Panel
        title="按模型"
        extra={top.length > 0 && !loading && (
          <span className="flex items-center gap-3 text-[12px] text-muted-foreground">
            <span className="inline-flex items-center gap-1.5"><span className="size-2 rounded-[3px]" style={{ background: IN_COLOR }} />输入</span>
            <span className="inline-flex items-center gap-1.5"><span className="size-2 rounded-[3px]" style={{ background: OUT_COLOR }} />输出</span>
          </span>
        )}
      >
        {loading ? (
          <div className="flex flex-col gap-3">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-8 w-full" />)}</div>
        ) : error ? (
          <ErrorState compact message={error} onRetry={onRetry} />
        ) : top.length === 0 ? (
          <p className="m-0 py-8 text-center text-[13px] text-muted-foreground">区间内没有模型调用</p>
        ) : (
          <ul className="m-0 flex list-none flex-col gap-3.5 p-0">{top.map((m) => <ModelRow key={m.model_id ?? m.name} model={m} max={max} />)}</ul>
        )}
      </Panel>
    </div>
  )
}
