import { Link } from 'react-router-dom'
import { Skeleton } from '@/components/shadcn/skeleton'
import type { AgentUsageRow } from '../../api'
import ErrorState from '../common/ErrorState'
import { formatPercent } from '../../utils/format'

// 工作台「智能体排行」（docs/15 OP-19）：全站按运行数取前 10，admin 与 developer 看同一份。
interface Props {
  agents: AgentUsageRow[] | null
  loading: boolean
  error: string | null
  onRetry: () => void
}

export default function AgentRankingCard({ agents, loading, error, onRetry }: Props) {
  const items = agents ?? []
  return (
    <section className="flex h-full flex-col rounded-xl border border-border bg-card">
      <div className="flex items-center justify-between border-b border-border px-3.5 py-2.5">
        <h3 className="m-0 text-[13px] font-semibold text-foreground">智能体排行</h3>
        <Link to="/agents" className="text-[12.5px] text-primary hover:underline">全部</Link>
      </div>
      <div className="flex min-h-0 flex-1 flex-col px-3 py-1">
        {error ? (
          <div className="py-2"><ErrorState message={error} onRetry={onRetry} compact /></div>
        ) : loading ? (
          [0, 1, 2, 3, 4].map((i) => (
            <div key={i} className="flex items-center justify-between gap-2 py-2">
              <Skeleton className="h-3.5 w-40" />
              <Skeleton className="h-3.5 w-20" />
            </div>
          ))
        ) : items.length === 0 ? (
          <div className="py-6 text-center text-[12.5px] text-muted-foreground">区间内还没有运行</div>
        ) : items.map((a, index) => (
          <Link key={a.agent_id} to={`/agents/${a.agent_id}`} className="flex items-center gap-2 rounded-md px-1 py-2 hover:bg-accent/50">
            <span className="w-5 shrink-0 text-[12.5px] text-muted-foreground">{index + 1}</span>
            <span className="min-w-0 flex-1 truncate text-[13.5px] text-foreground">{a.name}</span>
            <span className="shrink-0 text-[12.5px] text-muted-foreground">{a.total} 次 · 成功率 {formatPercent(a.success_rate)}</span>
          </Link>
        ))}
      </div>
    </section>
  )
}
