import { Copy, MessageSquare, Pencil, Rocket, Trash2 } from 'lucide-react'
import type { AgentRow } from '../../api'
import type { DataColumn } from '../table/DataTable'
import RowActions from '../table/RowActions'
import { CountCell, NameCell, StackCell, UpdatedCell } from '../table/cells'
import Badge from '../ui/Badge'
import ResourceLink from '../common/ResourceLink'
import StatusTag from '../common/StatusTag'
import TimeCell from '../common/TimeCell'

// 智能体列表列定义：名称进详情页，描述在名称下面；模型 / 模板可跳转；近 7 天运行数不计调试。
// 配置是草稿，状态旁标线上版本与"未发布修改"。排序走服务端：sortable 的列点表头触发 onSortChange。
interface Options {
  onChat: (a: AgentRow) => void
  onPublish: (a: AgentRow) => void
  onEdit: (a: AgentRow) => void
  onDuplicate: (a: AgentRow) => void
  onDelete: (a: AgentRow) => void
  duplicatingId?: number | null // 正在复制的行 ID：复制进行中所有行的"复制"都禁用（一次只复制一个，防连点复制出多份）
}

export function buildAgentColumns({ onChat, onPublish, onEdit, onDuplicate, onDelete, duplicatingId }: Options): DataColumn<AgentRow>[] {
  return [
    {
      key: 'name', header: '名称', sortable: true, primary: true, minWidth: 220,
      cell: (r) => (
        <NameCell name={r.name} to={`/agents/${r.id}`} description={r.description}
          // 模板改版不自动传播：提示开发者重新保存以按最新版本渲染
          after={r.prompt_template_outdated && <Badge tone="warning" title="绑定的提示词模板已有新版本，重新保存即按最新版本渲染">模板有新版本</Badge>} />
      ),
    },
    {
      key: 'status', header: '状态', width: 136, sortable: true,
      cell: (r) => (
        <span className="inline-flex flex-wrap items-center gap-1">
          <StatusTag domain="agent" value={r.status} />
          {r.published_version && <span className="text-[12px] tabular-nums text-muted-foreground">v{r.published_version}</span>}
          {/* 保存只改草稿，发布后才对外生效（docs/15 FR-039） */}
          {r.has_unpublished_changes && <Badge tone="warning" title="草稿与线上版本不同，发布后对外生效">有未发布修改</Badge>}
        </span>
      ),
    },
    { key: 'model_name', header: '模型', width: 150, hideOnMobile: true, cell: (r) => <ResourceLink type="model" id={r.model_id} name={r.model_name} /> },
    {
      key: 'bindings', header: '能力', width: 134, hideOnMobile: true,
      cell: (r) => (
        <StackCell sub={r.prompt_template_id
          ? <ResourceLink type="template" id={r.prompt_template_id} name={r.prompt_template_name ? `模板：${r.prompt_template_name}` : '模板'} />
          : undefined}>
          工具 {r.tool_ids?.length ?? 0} · 知识库 {r.kb_ids?.length ?? 0}
        </StackCell>
      ),
    },
    {
      key: 'runs_7d', header: '近 7 天运行', width: 104, align: 'right', hideOnMobile: true,
      cell: (r) => <StackCell sub={r.last_run_at ? <TimeCell value={r.last_run_at} mode="relative" /> : undefined}><CountCell count={r.runs_7d} to={`/runs?agent_id=${r.id}`} /></StackCell>,
    },
    { key: 'updated_at', header: '更新', width: 104, sortable: true, cell: (r) => <UpdatedCell at={r.updated_at} by={r.created_by_username} /> },
    {
      key: 'actions', header: '操作', width: 214, pinRight: true,
      cell: (r) => {
        const publishable = r.status !== 'published' || r.has_unpublished_changes
        return (
          <RowActions
            actions={[
              publishable
                ? { key: 'publish', label: r.status === 'offline' && !r.has_unpublished_changes ? '重新上线' : '发布', icon: <Rocket />, primary: true, onSelect: () => onPublish(r) }
                : { key: 'chat', label: '对话', icon: <MessageSquare />, onSelect: () => onChat(r) },
              { key: 'edit', label: '编辑', icon: <Pencil />, onSelect: () => onEdit(r) },
            ]}
            more={[
              publishable && { key: 'chat', label: '对话', icon: <MessageSquare />, disabled: r.status !== 'published', title: r.status === 'published' ? undefined : '发布后才能对话', onSelect: () => onChat(r) },
              // 复制只复制草稿配置，副本是草稿态（AG-13）
              { key: 'duplicate', label: duplicatingId === r.id ? '复制中…' : '复制一份', icon: <Copy />, disabled: duplicatingId != null, onSelect: () => onDuplicate(r) },
              { key: 'delete', label: '删除', icon: <Trash2 />, danger: true, confirm: `删除智能体「${r.name}」？会话、消息与运行记录会一并删除，无法恢复。`, onSelect: () => onDelete(r) },
            ]}
          />
        )
      },
    },
  ]
}
