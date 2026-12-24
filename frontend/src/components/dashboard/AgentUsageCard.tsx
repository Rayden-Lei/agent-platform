import { useState } from 'react'
import { Link } from 'react-router-dom'
import { Skeleton } from '@/components/shadcn/skeleton'
import type { AgentUsageRow } from '../../api'
import ErrorState from '../common/ErrorState'
import Panel from '../ui/Panel'
import Segmented from '../ui/Segmented'
import { formatNumber, formatPercent } from '../../utils/format'

// 工作台「智能体用量」（docs/15 OP-19）：全站排行与我创建的，同一组指标，用分段切换而不是并排两张几乎一样的卡片。
// 数据由页面取好传入，本组件不发请求。
export interface AgentUsageSource {
  data: { items: AgentUsageRow[] } | null
  loading: boolean
  error: string | null
  reload: () => void
}
interface Props {
  all: AgentUsageSource
  mine: AgentUsageSource
}

type Scope = 'all' | 'mine'
const SCOPES: { value: Scope; label: string }[] = [{ value: 'all', label: '全站' }, { value: 'mine', label: '我创建的' }]
const TOP = 6

export default function AgentUsageCard({ all, mine }: Props) {
  const [scope, setScope] = useState<Scope>('all')
  const source = scope === 'all' ? all : mine
  const items = (source.data?.items ?? []).slice(0, TOP)
  return (
    <Panel title="智能体用量" flush className="h-full" extra={<Segmented aria-label="统计范围" value={scope} options={SCOPES} onChange={setScope} />}>
      {source.error ? (
        <div className="p-3"><ErrorState message={source.error} onRetry={source.reload} compact /></div>
      ) : source.loading && !source.data ? (
        <div className="flex flex-col gap-4 p-4">{[0, 1, 2, 3, 4].map((i) => <Skeleton key={i} className="h-3.5 w-full" />)}</div>
      ) : items.length === 0 ? (
        <div className="flex flex-col items-center gap-2 py-10 text-[13px] text-muted-foreground">
          {scope === 'all' ? '区间内还没有运行' : '你创建的智能体还没有运行'}
          {scope === 'mine' && <Link to="/agents/new" className="text-primary hover:underline">创建智能体</Link>}
        </div>
      ) : (
        <ol className="m-0 list-none p-0">
          {items.map((a, index) => (
            <li key={a.agent_id} className="border-b border-border last:border-0">
              <Link to={`/agents/${a.agent_id}`} className="flex h-11 items-center gap-2.5 px-4 text-[13px] transition-colors hover:bg-accent/60">
                <span className="w-4 shrink-0 tabular-nums text-muted-foreground">{index + 1}</span>
                <span className="min-w-0 flex-1 truncate text-foreground">{a.name}</span>
                <span className="shrink-0 tabular-nums text-foreground">{formatNumber(a.total)} 次</span>
                <span className="w-14 shrink-0 text-right tabular-nums text-muted-foreground" title="成功率">{formatPercent(a.success_rate)}</span>
              </Link>
            </li>
          ))}
        </ol>
      )}
    </Panel>
  )
}
