import { useState } from 'react'
import { ChevronRight, Lock } from 'lucide-react'
import { listToolCalls, type ToolCallRow } from '../../api'
import { usePagedList } from '../../hooks/usePagedList'
import { formatDuration } from '../../utils/time'
import ContentHidden from '../common/ContentHidden'
import ErrorState from '../common/ErrorState'
import JsonView from '../common/JsonView'
import ResourceLink from '../common/ResourceLink'
import StatusTag from '../common/StatusTag'
import TimeCell from '../common/TimeCell'
import TablePagination from '../table/TablePagination'

// 工具调用列表（docs/15 RS-09），工具抽屉与运行详情共用：按工具看时标出来源与所属运行，按运行看时标出工具名。
// 用列表而不用 DataTable：参数与结果要展开看，而 DataTable 在窄屏换成卡片后没有展开。
interface Props {
  /** 固定的查询范围：按工具或按运行 */
  filters: { tool_id?: number; run_id?: number; status?: string }
  by: 'tool' | 'run'
  empty: string
}

// 折叠时露一行最要紧的：失败看原因，成功看传了什么
function Preview({ call }: { call: ToolCallRow }) {
  if (call.content_hidden) return <span className="inline-flex items-center gap-1 text-muted-foreground"><Lock className="size-3" aria-hidden="true" />内容不可见</span>
  if (call.error) return <span className={call.status === 'denied' ? 'text-muted-foreground' : 'text-destructive'}>{call.error}</span>
  return <span className="font-mono text-muted-foreground">{!call.arguments || call.arguments === '{}' ? '没有参数' : call.arguments}</span>
}

function CallItem({ call, by }: { call: ToolCallRow; by: Props['by'] }) {
  const [open, setOpen] = useState(false)
  return (
    <li className="rounded-lg border border-border bg-card">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        className="flex w-full min-w-0 items-start gap-2 rounded-lg px-3 py-2.5 text-left hover:bg-secondary"
      >
        <ChevronRight className={`mt-[3px] size-3.5 shrink-0 text-muted-foreground transition-transform ${open ? 'rotate-90' : ''}`} aria-hidden="true" />
        <span className="flex min-w-0 flex-1 flex-col gap-1">
          <span className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[13px]">
            <StatusTag domain="toolCall" value={call.status} />
            {by === 'run' ? <span className="font-medium text-foreground">{call.tool_name}</span> : <StatusTag domain="toolCallSource" value={call.source} />}
            <span className="tabular-nums text-muted-foreground">{formatDuration(call.duration_ms)}</span>
            <span className="ml-auto text-[12px] text-muted-foreground"><TimeCell value={call.started_at} /></span>
          </span>
          <span className="block truncate text-[12.5px]"><Preview call={call} /></span>
        </span>
      </button>
      {open && (
        <div className="flex flex-col gap-2.5 border-t border-border px-3 py-3">
          {(by === 'tool' ? call.run_id : call.tool_id) !== null && (
            <span className="text-[12.5px] text-muted-foreground">
              {by === 'tool' ? <>所属运行 <ResourceLink type="run" id={call.run_id} /></> : <>查看工具 <ResourceLink type="tool" id={call.tool_id} name={call.tool_name} /></>}
            </span>
          )}
          {call.content_hidden ? <ContentHidden /> : (
            <>
              {call.error && <p className="m-0 text-[13px] leading-relaxed break-words text-destructive">{call.error}</p>}
              <JsonView title="参数" value={call.arguments} empty="没有参数" maxHeight={200} />
              {call.result !== null && <JsonView title="返回" value={call.result} maxHeight={240} />}
            </>
          )}
        </div>
      )}
    </li>
  )
}

export default function ToolCallList({ filters, by, empty }: Props) {
  const list = usePagedList<ToolCallRow>(listToolCalls, { filters, pageSize: 10, errorText: '加载调用记录失败' })
  if (list.error) return <ErrorState compact message={list.error} onRetry={list.reload} />
  if (!list.items.length) {
    return (
      <p className="m-0 rounded-lg border border-dashed border-border px-3 py-6 text-center text-[13px] text-muted-foreground">
        {list.loading ? '加载中…' : empty}
      </p>
    )
  }
  return (
    <div>
      <ul className={`m-0 flex list-none flex-col gap-1.5 p-0 transition-opacity ${list.loading ? 'opacity-60' : ''}`} aria-busy={list.loading}>
        {list.items.map((c) => <CallItem key={c.id} call={c} by={by} />)}
      </ul>
      <TablePagination page={list.page} pageSize={list.pageSize} total={list.total} selectedCount={0} onPageChange={list.load} />
    </div>
  )
}
