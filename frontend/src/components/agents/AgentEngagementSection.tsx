import { getAgentEngagement } from '../../api'
import { useAsyncData } from '../../hooks/useAsyncData'
import ErrorState from '../common/ErrorState'
import StatusTag from '../common/StatusTag'
import StatCards from '../layout/StatCards'
import { formatPercent } from '../../utils/format'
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

  return (
    <div className="flex flex-col gap-3">
      <h3 className="m-0 text-[13px] font-semibold text-foreground">使用情况</h3>
      <StatCards items={items} loading={loading} cols={4} />
      <section className="rounded-xl border border-border bg-card">
        <div className="border-b border-border px-3.5 py-2.5">
          <h3 className="m-0 text-[13px] font-semibold text-foreground">按渠道</h3>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[360px] border-collapse text-[13.5px]">
            <thead className="bg-secondary">
              <tr>
                <th className="px-3 py-2 text-left text-[12.5px] font-medium text-muted-foreground">渠道</th>
                <th className="px-3 py-2 text-right text-[12.5px] font-medium text-muted-foreground">运行</th>
                <th className="px-3 py-2 text-right text-[12.5px] font-medium text-muted-foreground">成功</th>
                <th className="px-3 py-2 text-right text-[12.5px] font-medium text-muted-foreground">成功率</th>
              </tr>
            </thead>
            <tbody>
              {loading && (
                <tr className="border-t border-border">
                  <td colSpan={4} className="px-3 py-6 text-center text-[12.5px] text-muted-foreground">加载中…</td>
                </tr>
              )}
              {!loading && channels.length === 0 && (
                <tr className="border-t border-border">
                  <td colSpan={4} className="px-3 py-6 text-center text-[12.5px] text-muted-foreground">区间内没有运行</td>
                </tr>
              )}
              {!loading && channels.map((c) => (
                <tr key={c.source} className="border-t border-border">
                  <td className="px-3 py-2.5"><StatusTag domain="runSource" value={c.source} /></td>
                  <td className="px-3 py-2.5 text-right">{c.total}</td>
                  <td className="px-3 py-2.5 text-right">{c.success}</td>
                  <td className="px-3 py-2.5 text-right">{formatPercent(c.total ? c.success / c.total : null)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  )
}
