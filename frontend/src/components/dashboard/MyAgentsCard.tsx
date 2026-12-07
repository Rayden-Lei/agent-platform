import { Link } from 'react-router-dom'
import { Skeleton } from '@/components/shadcn/skeleton'
import type { AgentUsageRow } from '../../api'
import ErrorState from '../common/ErrorState'
import { formatPercent } from '../../utils/format'
import { fromNow } from '../../utils/time'

// 工作台「我创建的智能体」（docs/15 OP-19）：只统计当前用户创建的智能体，按运行数取前 5。
interface Props {
  agents: AgentUsageRow[] | null
  loading: boolean
  error: string | null
  onRetry: () => void
}

export default function MyAgentsCard({ agents, loading, error, onRetry }: Props) {
  const items = agents ?? []
  return (
    <section className="flex h-full flex-col rounded-xl border border-border bg-card">
      <div className="flex items-center justify-between border-b border-border px-3.5 py-2.5">
        <h3 className="m-0 text-[13px] font-semibold text-foreground">我创建的智能体</h3>
        <Link to="/agents" className="text-[12.5px] text-primary hover:underline">全部</Link>
      </div>
      <div className="flex min-h-0 flex-1 flex-col px-3 py-1">
        {error ? (
          <div className="py-2"><ErrorState message={error} onRetry={onRetry} compact /></div>
        ) : loading ? (
          [0, 1, 2].map((i) => (
            <div key={i} className="flex items-center justify-between gap-2 py-2">
              <Skeleton className="h-3.5 w-32" />
              <Skeleton className="h-3.5 w-16" />
            </div>
          ))
        ) : items.length === 0 ? (
          <div className="flex flex-col items-center gap-2 py-6 text-[12.5px] text-muted-foreground">
            还没有创建智能体
            <Link to="/agents/new" className="text-primary hover:underline">去创建</Link>
          </div>
        ) : items.map((a) => (
          <Link key={a.agent_id} to={`/agents/${a.agent_id}`} className="flex items-center justify-between gap-2 rounded-md px-1 py-2 hover:bg-accent/50">
            <div className="min-w-0">
              <div className="truncate text-[13.5px] text-foreground">{a.name}</div>
              <div className="text-[12px] text-muted-foreground">{a.last_run_at ? `最近运行 ${fromNow(a.last_run_at)}` : '还没有运行'}</div>
            </div>
            <div className="shrink-0 text-right">
              <div className="text-[13.5px] text-foreground">{a.total} 次</div>
              <div className="text-[12px] text-muted-foreground">成功率 {formatPercent(a.success_rate)}</div>
            </div>
          </Link>
        ))}
      </div>
    </section>
  )
}
