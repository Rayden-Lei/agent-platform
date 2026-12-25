import { useEffect, useRef, useState } from 'react'
import { ChevronRight } from 'lucide-react'
import type { RunNodeRow } from '../../../api'
import JsonView from '../../../components/common/JsonView'
import { NODE_TYPE_LABEL } from '../../../constants/status'
import { formatDuration } from '../../../utils/time'
import NodeStatusIcon from './NodeStatusIcon'
import { lastLog } from './nodeStates'

// 一次运行里各节点的先后与结果：点一行在画布上定位到它，并展开这一次的输入输出。循环里跑多次的每次一行。
interface Props {
  rows: RunNodeRow[]
  activeId: string | undefined // 画布上选中的节点：对应的行展开并滚到眼前
  onSelect: (nodeId: string) => void
}

const truncated = (label: string, length: number | null) => (length === null ? label : `${label}（已截断，原文 ${length.toLocaleString()} 字）`)

export default function NodeRunList({ rows, activeId, onSelect }: Props) {
  // 在列表里点过的那一行（rowId 为 null 是点了收起）。换选别的节点后以画布为准，展开那个节点最近的一次；
  // 点的节点已经不在画布上时画布没有选中，仍按这里点的来
  const [picked, setPicked] = useState<{ nodeId: string; rowId: number | null } | null>(null)
  const openId = picked && (activeId === undefined || picked.nodeId === activeId) ? picked.rowId : lastLog(rows, activeId)?.id
  const openRow = useRef<HTMLDivElement>(null)
  useEffect(() => { openRow.current?.scrollIntoView({ block: 'nearest', behavior: 'smooth' }) }, [openId])

  const toggle = (row: RunNodeRow, open: boolean) => {
    setPicked({ nodeId: row.node_id, rowId: open ? null : row.id })
    if (!open) onSelect(row.node_id)
  }

  return (
    <div className="flex flex-col gap-0.5">
      {rows.map((r) => {
        const open = r.id === openId
        return (
          <div key={r.id} ref={open ? openRow : undefined}>
            <button
              type="button"
              aria-expanded={open}
              onClick={() => toggle(r, open)}
              className={`flex min-h-8 w-full items-center gap-2 rounded-md px-2 text-left text-[12.5px] transition-colors hover:bg-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring ${open ? 'bg-accent' : ''}`}
            >
              <NodeStatusIcon status={r.status} />
              <span className="min-w-0 flex-1 truncate text-foreground">{r.node_title ?? NODE_TYPE_LABEL[r.node_type] ?? r.node_id}</span>
              {r.attempt > 1 && <span className="shrink-0 text-[11.5px] text-muted-foreground">第 {r.attempt} 次尝试</span>}
              <span className="shrink-0 tabular-nums text-[11.5px] text-muted-foreground">{formatDuration(r.duration_ms, '')}</span>
              <ChevronRight className={`size-3.5 shrink-0 text-muted-foreground transition-transform ${open ? 'rotate-90' : ''}`} />
            </button>
            {open && (
              <div className="flex flex-col gap-2 px-2 pb-2 pt-1.5">
                {r.error && <p className="m-0 break-words text-[12px] leading-relaxed text-destructive">{r.error}</p>}
                <JsonView title={truncated('输入', r.input_original_length)} value={r.input} maxHeight={140} />
                <JsonView title={truncated('输出', r.output_original_length)} value={r.output} maxHeight={180} />
              </div>
            )}
          </div>
        )
      })}
    </div>
  )
}
