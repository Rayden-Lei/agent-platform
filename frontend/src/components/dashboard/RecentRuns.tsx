import { Link, useNavigate } from 'react-router-dom'
import { Skeleton } from '@/components/shadcn/skeleton'
import type { RunRow } from '../../api'
import ResourceLink from '../common/ResourceLink'
import StatusTag from '../common/StatusTag'
import TimeCell from '../common/TimeCell'
import Panel from '../ui/Panel'
import { formatDuration } from '../../utils/time'

// 最近运行：固定几行、无分页的行列表，点行进详情。
interface Props { runs: RunRow[]; loading: boolean }

export default function RecentRuns({ runs, loading }: Props) {
  const navigate = useNavigate()
  return (
    <Panel title="最近运行" flush className="h-full" extra={<Link to="/runs" className="text-[12.5px] text-primary hover:underline">全部</Link>}>
      {loading ? (
        <div className="flex flex-col gap-4 p-4">{[0, 1, 2, 3, 4].map((i) => <Skeleton key={i} className="h-3.5 w-full" />)}</div>
      ) : runs.length === 0 ? (
        <p className="m-0 py-10 text-center text-[13px] text-muted-foreground">还没有运行记录</p>
      ) : (
        <ul className="m-0 list-none p-0 text-[13px]">
          {runs.map((r) => (
            <li
              key={r.id}
              className="flex h-11 cursor-pointer items-center gap-3 border-b border-border px-4 transition-colors last:border-0 hover:bg-accent/60"
              onClick={() => navigate(`/runs/${r.id}`)}
            >
              <span className="w-[62px] shrink-0"><StatusTag domain="run" value={r.status} /></span>
              <span className="min-w-0 flex-1 truncate">
                {r.run_type === 'chat'
                  ? <ResourceLink type="agent" id={r.agent_id} name={r.agent_name} />
                  : <ResourceLink type="workflow" id={r.workflow_id} name={r.workflow_name} />}
              </span>
              <span className="hidden w-20 shrink-0 text-muted-foreground sm:block"><StatusTag domain="runSource" value={r.source} /></span>
              <span className="hidden w-16 shrink-0 text-right tabular-nums text-muted-foreground sm:block">{r.finished_at ? formatDuration(r.latency_ms) : '-'}</span>
              {/* 整行可点只对鼠标有效，时间做成真链接，键盘也进得去 */}
              <Link to={`/runs/${r.id}`} onClick={(e) => e.stopPropagation()} className="w-[72px] shrink-0 text-right text-muted-foreground hover:text-foreground" aria-label={`查看运行 #${r.id}`}>
                <TimeCell value={r.started_at} mode="relative" />
              </Link>
            </li>
          ))}
        </ul>
      )}
    </Panel>
  )
}
