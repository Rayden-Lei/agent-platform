import { useEffect, useState } from 'react'
import { ChevronRight } from 'lucide-react'
import { listRuns } from '../../../api'
import StatusTag from '../../../components/common/StatusTag'
import { useAsyncData } from '../../../hooks/useAsyncData'
import { formatDuration, fromNow } from '../../../utils/time'
import NodeStatusIcon from './NodeStatusIcon'

// 这个工作流最近的运行（试运行与正式运行都有）：点一条把它的状态叠加到画布上。展开时才查。
interface Props { workflowId: number; currentId: number | undefined; finishedId: number | undefined; onOpen: (runId: number) => void }

export default function RunHistory({ workflowId, currentId, finishedId, onOpen }: Props) {
  const [expanded, setExpanded] = useState(false)
  const { data, error, reload } = useAsyncData(() => listRuns({ workflow_id: workflowId, page: 1, page_size: 10 }), [workflowId], { errorText: '加载运行记录失败', auto: false })
  // 展开时、以及每跑完一次都刷新
  useEffect(() => { if (expanded) void reload(true) }, [expanded, finishedId, reload])
  return (
    <div className="flex flex-col gap-0.5">
      <button type="button" aria-expanded={expanded} onClick={() => setExpanded(!expanded)} className="flex min-h-8 items-center gap-1 text-left text-[13px] font-semibold text-foreground">
        <ChevronRight className={`size-3.5 text-muted-foreground transition-transform ${expanded ? 'rotate-90' : ''}`} />最近的运行
      </button>
      {expanded && error && <p className="m-0 px-2 text-[12.5px] text-destructive">{error}</p>}
      {expanded && !data && !error && <p className="m-0 px-2 text-[12.5px] text-muted-foreground">加载中…</p>}
      {expanded && data && !data.items.length && <p className="m-0 px-2 text-[12.5px] text-muted-foreground">还没有运行过。</p>}
      {expanded && data?.items.map((r) => (
        <button
          key={r.id}
          type="button"
          aria-pressed={r.id === currentId}
          onClick={() => onOpen(r.id)}
          className={`flex min-h-8 w-full items-center gap-2 rounded-md px-2 text-left text-[12.5px] hover:bg-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring ${r.id === currentId ? 'bg-accent' : ''}`}
        >
          <NodeStatusIcon status={r.status} />
          <StatusTag domain="runSource" value={r.source} />
          <span className="min-w-0 flex-1 truncate text-muted-foreground">{fromNow(r.started_at)}</span>
          <span className="shrink-0 tabular-nums text-[11.5px] text-muted-foreground">{r.finished_at ? formatDuration(r.latency_ms) : ''}</span>
        </button>
      ))}
    </div>
  )
}
