import { getAgentEngagement } from '../../api'
import { useAsyncData } from '../../hooks/useAsyncData'
import ErrorState from '../common/ErrorState'
import StatusTag from '../common/StatusTag'
import StatCards from '../layout/StatCards'
import Panel from '../ui/Panel'
import { formatNumber, formatPercent } from '../../utils/format'
import { formatDuration } from '../../utils/time'

// 智能体使用情况（docs/15 OP-07）：活跃 / 新增用户、会话轮数、满意度、首字耗时 + 按渠道运行拆分。
// 数据与天数由上层（AgentStatsTab）传入，与运行指标共用同一个天数切换。
interface Props {
  agentId: number
  days: number
}

export default function AgentEngagementSection({ agentId, days }: Props) {
  const engagement = useAsyncData(() => getAgentEngagement(agentId, days), [agentId, days], { errorText: '加载使用情况失败' })
  const data = engagement.data
  const loading = engagement.loading && !data
  if (engagement.error) return <ErrorState message={engagement.error} onRetry={() => engagement.reload()} compact />

  const items = [
    { key: 'active', title: '活跃用户', value: data?.active_users ?? 0 },
    { key: 'new', title: '新用户', value: data?.new_users ?? 0 },
    { key: 'conv', title: '会话', value: data?.conversations ?? 0 },
    { key: 'turns', title: '平均轮数', value: data?.avg_turns ?? '-' },
    // 满意度分母为 0（没有赞也没有踩）时后端返回 null，formatPercent 显示 "-"
    { key: 'satisfaction', title: '满意度', value: formatPercent(data?.satisfaction) },
    { key: 'first', title: '平均首字', value: formatDuration(data?.avg_first_token_ms) },
    { key: 'p95', title: 'P95 首字', value: formatDuration(data?.p95_first_token_ms) },
  ]
  const channels = data?.by_channel ?? []
  const max = Math.max(1, ...channels.map((c) => c.total))

  return (
    <>
      <h3 className="m-0 mt-2 text-[13.5px] font-semibold text-foreground">使用情况</h3>
      <StatCards items={items} loading={loading} cols={7} />
      <Panel title="按渠道" flush>
        {loading || channels.length === 0 ? (
          <p className="m-0 py-6 text-center text-[13px] text-muted-foreground">{loading ? '加载中…' : '区间内没有运行'}</p>
        ) : (
          <ul className="m-0 list-none p-0 text-[13px]">
            {channels.map((c) => (
              <li key={c.source} className="flex h-11 items-center gap-4 border-b border-border px-4 last:border-0">
                <span className="w-20 shrink-0"><StatusTag domain="runSource" value={c.source} /></span>
                <span className="h-1.5 min-w-0 flex-1 overflow-hidden rounded-full bg-secondary" aria-hidden="true">
                  <span className="block h-full rounded-full bg-primary" style={{ width: `${(c.total / max) * 100}%` }} />
                </span>
                <span className="w-16 shrink-0 text-right tabular-nums text-foreground">{formatNumber(c.total)} 次</span>
                <span className="w-24 shrink-0 text-right tabular-nums text-muted-foreground">成功 {formatPercent(c.total ? c.success / c.total : null)}</span>
              </li>
            ))}
          </ul>
        )}
      </Panel>
    </>
  )
}
