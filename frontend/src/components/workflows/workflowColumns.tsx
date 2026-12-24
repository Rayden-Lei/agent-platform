import { Copy, Pencil, Play, Rocket, Trash2 } from 'lucide-react'
import type { WorkflowRow } from '../../api'
import type { DataColumn } from '../table/DataTable'
import RowActions from '../table/RowActions'
import { CountCell, NameCell, StackCell, UpdatedCell } from '../table/cells'
import Badge from '../ui/Badge'
import StatusTag from '../common/StatusTag'
import TimeCell from '../common/TimeCell'
import { paletteOf } from '../../pages/workflow/palette'

interface Options {
  onRun: (wf: WorkflowRow) => void
  onPublish: (wf: WorkflowRow) => void
  onDuplicate: (wf: WorkflowRow) => void
  onDelete: (wf: WorkflowRow) => void
}

// 节点类型统计的中文摘要：把 {agent: 2, tool: 1} 变成 "智能体 2 · 工具 1"
export function nodeTypeSummary(types: Record<string, number>): string {
  return Object.entries(types || {}).map(([t, n]) => `${paletteOf(t)?.label ?? t} ${n}`).join(' · ')
}

// 工作流列表列定义：名称进详情页，描述在名称下面；近 7 天运行可跳运行记录。
// 状态旁显示线上版本号（published_version）与"有未发布修改"：草稿修订号 version 只在编辑器里有意义，
// 列表里看线上是哪一版才是用户关心的（FR-075）。
export function buildWorkflowColumns({ onRun, onPublish, onDuplicate, onDelete }: Options): DataColumn<WorkflowRow>[] {
  return [
    { key: 'name', header: '名称', primary: true, sortable: true, minWidth: 220, cell: (r) => <NameCell name={r.name} to={`/workflows/${r.id}`} description={r.description} /> },
    {
      key: 'status', header: '状态', width: 150, sortable: true,
      cell: (r) => (
        <span className="inline-flex flex-wrap items-center gap-1">
          <StatusTag domain="workflow" value={r.status} />
          {r.published_version && <span className="text-[12px] tabular-nums text-muted-foreground">v{r.published_version}</span>}
          {r.has_unpublished_changes && <Badge tone="warning" title={`草稿已改到修订 ${r.version}，发布后对外生效`}>有未发布修改</Badge>}
        </span>
      ),
    },
    {
      key: 'node_count', header: '节点', width: 180, hideOnMobile: true,
      cell: (r) => (r.node_count
        ? <StackCell sub={<span title={nodeTypeSummary(r.node_types)}>{nodeTypeSummary(r.node_types)}</span>}>{r.node_count} 个</StackCell>
        : <Badge tone="warning">空流程</Badge>),
    },
    { key: 'schedules_count', header: '定时任务', width: 86, align: 'right', hideOnMobile: true, cell: (r) => <CountCell count={r.schedules_count} /> },
    {
      key: 'runs_7d', header: '近 7 天运行', width: 116, align: 'right', hideOnMobile: true,
      cell: (r) => <StackCell sub={r.last_run_at ? <TimeCell value={r.last_run_at} mode="relative" /> : undefined}><CountCell count={r.runs_7d} to={`/runs?workflow_id=${r.id}`} /></StackCell>,
    },
    { key: 'updated_at', header: '更新', width: 112, sortable: true, hideOnMobile: true, cell: (r) => <UpdatedCell at={r.updated_at} by={r.created_by_username} /> },
    {
      key: 'actions', header: '操作', width: 196, pinRight: true,
      cell: (r) => {
        // 从未发布时必须能发；已发布且草稿有改动时提示可发；与线上一致时不给发布（点了也是 unchanged）
        const publishable = r.published_version === null || r.has_unpublished_changes
        // 线上没发布时无从运行，禁用并说明（与后端的 403 口径一致，只是提前告诉用户）
        const runAction = { key: 'run', label: '运行', icon: <Play />, disabled: !r.node_count || !r.published_version, title: r.published_version ? undefined : '工作流还没发布，不能运行', onSelect: () => onRun(r) }
        return (
          <RowActions
            actions={[
              publishable ? { key: 'publish', label: '发布', icon: <Rocket />, primary: true, onSelect: () => onPublish(r) } : runAction,
              { key: 'edit', label: '编辑', icon: <Pencil />, to: `/workflows/${r.id}/edit` },
            ]}
            more={[
              publishable && runAction,
              { key: 'duplicate', label: '复制一份', icon: <Copy />, onSelect: () => onDuplicate(r) },
              { key: 'delete', label: '删除', icon: <Trash2 />, danger: true, confirm: `删除工作流「${r.name}」？关联的定时任务会一并删除，无法恢复。`, onSelect: () => onDelete(r) },
            ]}
          />
        )
      },
    },
  ]
}
