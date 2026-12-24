import { useState } from 'react'
import { getAgentUsage, getDailyRunStats, getWorkflowUsage, type AgentUsageRow, type WorkflowUsageRow } from '../../api'
import { useAsyncData } from '../../hooks/useAsyncData'
import ChartCard from '../charts/ChartCard'
import { CHART_HEIGHT } from '../charts/theme'
import RunTrend from '../charts/RunTrend'
import TrendLine from '../charts/TrendLine'
import StatCards from '../layout/StatCards'
import Segmented from '../ui/Segmented'
import AgentEngagementSection from './AgentEngagementSection'
import { compactNumber, formatCost, formatNumber, formatPercent } from '../../utils/format'
import { formatDuration } from '../../utils/time'

// 单个对象的运行统计页签（智能体 / 工作流共用）：区间内指标卡 + 按状态趋势 + Token 趋势。
interface Props {
  agentId?: number
  workflowId?: number
}

const RANGES = [{ label: '近 7 天', value: 7 }, { label: '近 30 天', value: 30 }, { label: '近 90 天', value: 90 }]

export default function AgentStatsTab({ agentId, workflowId }: Props) {
  const [days, setDays] = useState(7)
  const filter = agentId ? { agent_id: agentId } : { workflow_id: workflowId }
  type UsageResult = { days: number; items: (AgentUsageRow | WorkflowUsageRow)[] }
  const usage = useAsyncData<UsageResult>(() => (agentId ? getAgentUsage({ days, agent_id: agentId }) : getWorkflowUsage({ days, workflow_id: workflowId })), [days, agentId, workflowId])
  const daily = useAsyncData(() => getDailyRunStats({ days, ...filter }), [days, agentId, workflowId])
  const row = usage.data?.items[0]
  const items = [
    { key: 'total', title: '运行', value: row?.total ?? 0 },
    { key: 'rate', title: '成功率', value: formatPercent(row?.success_rate) },
    { key: 'failed', title: '失败', value: row?.failed ?? 0, danger: !!row?.failed },
    { key: 'latency', title: '平均耗时', value: formatDuration(row?.avg_latency_ms) },
    { key: 'tokens', title: 'Token', value: formatNumber(row?.total_tokens ?? 0) },
    { key: 'cost', title: '成本', value: formatCost(row?.cost ?? 0) },
  ]
  const tokens = (daily.data?.items ?? []).map((d) => ({ date: d.date.slice(5), value: d.total_tokens }))
  const hasData = (daily.data?.items ?? []).some((d) => d.total > 0)
  return (
    <div className="flex flex-col gap-3">
      <div className="flex items-center justify-between gap-3">
        <h3 className="m-0 text-[13.5px] font-semibold text-foreground">运行情况</h3>
        <Segmented aria-label="统计区间" value={days} options={RANGES} onChange={setDays} />
      </div>
      <StatCards items={items} loading={usage.loading && !usage.data} cols={6} />
      <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
        <ChartCard title="运行趋势" loading={daily.loading && !daily.data} error={daily.error} onRetry={() => daily.reload()} empty={!hasData} emptyText="区间内没有运行">
          <RunTrend daily={daily.data?.items ?? []} height={CHART_HEIGHT} />
        </ChartCard>
        <ChartCard title="Token 消耗" loading={daily.loading && !daily.data} error={daily.error} onRetry={() => daily.reload()} empty={!tokens.some((t) => t.value > 0)} emptyText="区间内没有 Token 消耗">
          <TrendLine data={tokens} height={CHART_HEIGHT} area yFormatter={compactNumber} />
        </ChartCard>
      </div>
      {/* 使用情况只在智能体维度有意义（工作流统计没有用户 / 满意度 / 首字口径） */}
      {agentId ? <AgentEngagementSection agentId={agentId} days={days} /> : null}
    </div>
  )
}
