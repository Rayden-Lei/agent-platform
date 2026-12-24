import { Pencil, Play, Trash2 } from 'lucide-react'
import { Link } from 'react-router-dom'
import type { ScheduleRow } from '../../api'
import type { DataColumn } from '../table/DataTable'
import RowActions from '../table/RowActions'
import { Dash, NameCell, StackCell } from '../table/cells'
import Badge from '../ui/Badge'
import EnableSwitch from '../common/EnableSwitch'
import ResourceLink from '../common/ResourceLink'
import StatusTag from '../common/StatusTag'
import TimeCell from '../common/TimeCell'
import { describeCron } from '../../utils/cron'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/shadcn/tooltip'

interface Options {
  schedulerRunning: boolean
  onOpen: (s: ScheduleRow) => void
  onToggle: (s: ScheduleRow) => Promise<unknown>
  onRunNow: (s: ScheduleRow) => void
  onEdit: (s: ScheduleRow) => void
  onDelete: (s: ScheduleRow) => void
}

// 下次运行列：启用且注册成功才有时间；否则说明原因（停用 / cron 非法 / 调度器未运行）
export function NextRunCell({ row, schedulerRunning }: { row: ScheduleRow; schedulerRunning: boolean }) {
  if (row.next_run_at) return <TimeCell value={row.next_run_at} mode="relative" />
  if (!row.is_enabled) return <span className="text-muted-foreground">已停用</span>
  if (!row.cron_valid) return <Badge tone="danger">cron 非法</Badge>
  if (!schedulerRunning) {
    return (
      <Tooltip>
        <TooltipTrigger asChild><span><Badge tone="warning">调度器未运行</Badge></span></TooltipTrigger>
        <TooltipContent>本进程调度器未运行，任务不会触发</TooltipContent>
      </Tooltip>
    )
  }
  return (
    <Tooltip>
      <TooltipTrigger asChild><span><Badge tone="warning">未注册</Badge></span></TooltipTrigger>
      <TooltipContent>调度器里没有这个任务的注册，重启后端或重新启用一次</TooltipContent>
    </Tooltip>
  )
}

// 执行计划：能翻成人话的上面写人话、下面写 cron 原文；翻不了的只写原文
export function CronCell({ row }: { row: ScheduleRow }) {
  const code = <code className="font-mono text-[12px]">{row.cron}</code>
  if (!row.cron_valid) return <span className="inline-flex items-center gap-1.5">{code}<Badge tone="danger">非法</Badge></span>
  const text = describeCron(row.cron)
  return text ? <StackCell sub={code}>{text}</StackCell> : code
}

// 定时任务列表列定义：工作流可跳转；cron 非法标红；最近运行给运行记录链接与状态。
export function buildScheduleColumns({ schedulerRunning, onOpen, onToggle, onRunNow, onEdit, onDelete }: Options): DataColumn<ScheduleRow>[] {
  return [
    { key: 'name', header: '名称', primary: true, sortable: true, minWidth: 200, cell: (r) => <NameCell name={r.name} onOpen={() => onOpen(r)} /> },
    { key: 'workflow_id', header: '工作流', width: 170, hideOnMobile: true, cell: (r) => <ResourceLink type="workflow" id={r.workflow_id} name={r.workflow_name || `#${r.workflow_id}`} /> },
    { key: 'cron', header: '执行计划', width: 150, cell: (r) => <CronCell row={r} /> },
    { key: 'next', header: '下次运行', width: 120, hideOnMobile: true, cell: (r) => <NextRunCell row={r} schedulerRunning={schedulerRunning} /> },
    {
      key: 'last_run_at', header: '最近运行', width: 140, sortable: true, hideOnMobile: true,
      cell: (r) => (r.last_run_at ? (
        <StackCell sub={<TimeCell value={r.last_run_at} mode="relative" />}>
          <span className="inline-flex items-center gap-1.5">
            <StatusTag domain="run" value={r.last_run_status} />
            {r.last_run_id ? <Link to={`/runs/${r.last_run_id}`} className="text-primary hover:underline">#{r.last_run_id}</Link> : null}
          </span>
        </StackCell>
      ) : <Dash />),
    },
    { key: 'username', header: '创建人', width: 88, hideOnMobile: true, cell: (r) => r.username || <Dash /> },
    { key: 'status', header: '启用', width: 70, cell: (r) => <EnableSwitch checked={r.is_enabled} onToggle={() => onToggle(r)} /> },
    {
      key: 'actions', header: '操作', width: 150, pinRight: true,
      cell: (r) => (
        <RowActions
          actions={[{ key: 'run', label: '立即运行', icon: <Play />, confirm: '立即触发一次？会按任务的固定输入运行工作流。', onSelect: () => onRunNow(r) }]}
          more={[
            { key: 'edit', label: '编辑', icon: <Pencil />, onSelect: () => onEdit(r) },
            { key: 'delete', label: '删除', icon: <Trash2 />, danger: true, confirm: `删除定时任务「${r.name}」？之后不再自动触发，历史运行记录保留。`, onSelect: () => onDelete(r) },
          ]}
        />
      ),
    },
  ]
}
