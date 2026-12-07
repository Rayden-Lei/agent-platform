import { useState } from 'react'
import { Link } from 'react-router-dom'
import { listScheduleFires, type ScheduleFireRow } from '../../api'
import { statusOptions } from '../../constants/status'
import { usePagedList } from '../../hooks/usePagedList'
import EmptyState from '../common/EmptyState'
import StatusTag from '../common/StatusTag'
import TimeCell from '../common/TimeCell'
import DataTable, { type DataColumn } from '../table/DataTable'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/shadcn/select'

// 定时任务抽屉的「触发记录」页签（docs/15 OP-12）：每次触发一条，成功 / 失败 / 跳过 / 错过都能查。
// 服务端分页 + 状态筛选；组件只在页签被选中时挂载，打开页签才发请求。
interface Props { scheduleId: number }

const TRIGGER_LABEL: Record<string, string> = { cron: '定时', manual: '手动' }

const COLUMNS: DataColumn<ScheduleFireRow>[] = [
  { key: 'fire_at', header: '计划时刻', width: 170, primary: true, cell: (r) => <TimeCell value={r.fire_at} /> },
  { key: 'trigger', header: '触发方式', width: 90, cell: (r) => TRIGGER_LABEL[r.trigger] ?? r.trigger },
  { key: 'status', header: '状态', width: 90, cell: (r) => <StatusTag domain="scheduleFire" value={r.status} /> },
  { key: 'reason', header: '原因', cell: (r) => r.reason || <span style={{ color: 'var(--fg-subtle)' }}>-</span> },
  {
    key: 'run_id', header: '关联运行', width: 100,
    cell: (r) => (r.run_id
      ? <Link to={`/runs/${r.run_id}`} className="whitespace-nowrap" style={{ color: 'var(--accent)' }}>#{r.run_id}</Link>
      : <span style={{ color: 'var(--fg-subtle)' }}>-</span>),
  },
]

export default function ScheduleFiresTab({ scheduleId }: Props) {
  const [status, setStatus] = useState<string | undefined>()
  const list = usePagedList<ScheduleFireRow>((params) => listScheduleFires(scheduleId, params), {
    filters: { status }, pageSize: 10,
  })
  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <Select value={status ?? 'all'} onValueChange={(v) => setStatus(v === 'all' ? undefined : v)}>
          <SelectTrigger size="sm" className="h-8 w-[120px] text-[13px]" aria-label="触发状态">
            <SelectValue placeholder="全部状态" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">全部状态</SelectItem>
            {statusOptions('scheduleFire').map((o) => <SelectItem key={o.value} value={o.value}>{o.label}</SelectItem>)}
          </SelectContent>
        </Select>
        <span className="text-[12.5px] text-muted-foreground">
          定时触发按分钟去重；手动触发每次都会执行，跳过与失败带原因。
        </span>
      </div>
      <DataTable
        columns={COLUMNS}
        rows={list.items}
        rowKey={(r) => r.id}
        loading={list.loading}
        error={list.error}
        empty={<EmptyState description="还没有触发记录：任务启用后每到点都会留一条" />}
        onRetry={list.reload}
        page={list.page}
        pageSize={list.pageSize}
        total={list.total}
        onPageChange={list.load}
      />
    </div>
  )
}
