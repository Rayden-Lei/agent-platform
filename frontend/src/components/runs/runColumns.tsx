import { Check, X } from 'lucide-react'
import { Link } from 'react-router-dom'
import type { RunRow } from '../../api'
import type { DataColumn } from '../table/DataTable'
import RowActions from '../table/RowActions'
import { Dash, StackCell } from '../table/cells'
import RunActions from './RunActions'
import RunOwner from './RunOwner'
import StatusTag from '../common/StatusTag'
import TimeCell from '../common/TimeCell'
import TokenUsage from '../common/TokenUsage'
import { statusLabel } from '../../constants/status'
import { formatCost } from '../../utils/format'
import { formatDuration } from '../../utils/time'

// 运行记录的列定义：全局运行记录页与详情页里的嵌入表共用；sortable 的列由 DataTable 触发服务端排序。
interface Options {
  onReview?: (run: RunRow, decision: 'approved' | 'rejected') => void
  reviewing?: number | null
  onChanged?: () => void // 行内取消 / 标记失败之后刷新列表
  hideOwner?: boolean // 详情页里已知归属，不重复显示
}

// 出错的运行直接把原因写在第二行：这是翻运行记录时最想知道的一句，不该要横向滚动到最右边才看得到
function reasonOf(r: RunRow) {
  if (r.error) return <span className={r.status === 'failed' ? 'text-destructive' : undefined} title={r.error}>{r.error}</span>
  return null
}

export function buildRunColumns({ onReview, reviewing, onChanged, hideOwner = false }: Options): DataColumn<RunRow>[] {
  const columns: DataColumn<RunRow>[] = [
    {
      key: 'id', header: '运行', width: 92, sortable: true,
      cell: (r) => <StackCell sub={statusLabel('runType', r.run_type)}><Link to={`/runs/${r.id}`} onClick={(e) => e.stopPropagation()} className="font-medium tabular-nums text-foreground hover:text-primary">#{r.id}</Link></StackCell>,
    },
    { key: 'status', header: '状态', width: 92, cell: (r) => <StatusTag domain="run" value={r.stuck ? 'stuck' : r.status} /> },
  ]
  if (hideOwner) {
    columns.push({ key: 'detail', header: '模型 / 错误', minWidth: 200, hideOnMobile: true, cell: (r) => reasonOf(r) ?? r.model_name ?? <Dash /> })
  } else {
    columns.push({
      // 归属按实际填了哪个归属列判断：模型对话的 run_type 也是 chat，但没有智能体（docs/17 §3.1）
      key: 'owner', header: '归属', minWidth: 200,
      cell: (r) => <StackCell sub={reasonOf(r) ?? (r.agent_id ? r.model_name ?? undefined : undefined)}><RunOwner run={r} /></StackCell>,
    })
  }
  columns.push(
    { key: 'source', header: '触发', width: 100, hideOnMobile: true, cell: (r) => <StackCell sub={r.username ?? undefined}>{statusLabel('runSource', r.source)}</StackCell> },
    {
      key: 'cost', header: '成本', width: 96, align: 'right', sortable: true, hideOnMobile: true,
      cell: (r) => (r.token_usage?.total_tokens
        ? <StackCell sub={<TokenUsage usage={r.token_usage} cost={r.cost} compact />}><span className="tabular-nums">{formatCost(r.cost)}</span></StackCell>
        : <Dash />),
    },
    // 耗时 0 = 不知道跑了多久（隔很久才被收尾），不是真的 0 毫秒
    { key: 'latency_ms', header: '耗时', width: 108, align: 'right', sortable: true, hideOnMobile: true, cell: (r) => (r.finished_at && r.latency_ms ? <span className="tabular-nums">{formatDuration(r.latency_ms)}</span> : <Dash />) },
    { key: 'started_at', header: '开始时间', width: 164, sortable: true, cell: (r) => <span className="tabular-nums"><TimeCell value={r.started_at} /></span> },
  )
  if (onReview) {
    columns.push({
      key: 'actions', header: '操作', width: 172, pinRight: true,
      cell: (r) => {
        if (r.status === 'awaiting_review') {
          return (
            <RowActions actions={[
              { key: 'approve', label: '通过', icon: <Check />, primary: true, disabled: reviewing === r.id, onSelect: () => onReview(r, 'approved') },
              { key: 'reject', label: '拒绝', icon: <X />, disabled: reviewing === r.id, onSelect: () => onReview(r, 'rejected') },
            ]} />
          )
        }
        if (r.status === 'running' && onChanged) return <span onClick={(e) => e.stopPropagation()}><RunActions run={r} onDone={onChanged} /></span>
        return <RowActions actions={[{ key: 'detail', label: '详情', to: `/runs/${r.id}` }]} />
      },
    })
  }
  return columns
}
