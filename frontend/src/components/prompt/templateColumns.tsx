import { MessagesSquare, Pencil, Trash2 } from 'lucide-react'
import type { PromptTemplateRow } from '../../api'
import type { DataColumn } from '../table/DataTable'
import RowActions from '../table/RowActions'
import { CountCell, NameCell, UpdatedCell } from '../table/cells'
import Badge from '../ui/Badge'

interface Options {
  onOpen: (t: PromptTemplateRow) => void
  onEdit: (t: PromptTemplateRow) => void
  onDelete: (t: PromptTemplateRow) => void
}

// 变量多的模板只露前几个，其余收成 +N：全部铺开会把行撑成三四行高
const VISIBLE_VARIABLES = 3

// 模板列表列定义：名称打开抽屉；变量列标出必填；智能体数可跳到按模板筛选的智能体列表。
export function buildTemplateColumns({ onOpen, onEdit, onDelete }: Options): DataColumn<PromptTemplateRow>[] {
  return [
    { key: 'name', header: '名称', sortable: true, primary: true, minWidth: 280, cell: (r) => <NameCell name={r.name} onOpen={() => onOpen(r)} description={r.description} /> },
    {
      key: 'variables', header: '变量', minWidth: 220, hideOnMobile: true,
      cell: (r) => (r.variables.length
        ? (
          <span className="inline-flex items-center gap-1" title={r.variables.map((v) => v.name + (v.required ? '（必填）' : '')).join('、')}>
            {r.variables.slice(0, VISIBLE_VARIABLES).map((v) => <Badge key={v.name} tone="neutral">{v.name}{v.required ? ' *' : ''}</Badge>)}
            {r.variables.length > VISIBLE_VARIABLES && <span className="text-[12px] text-muted-foreground">+{r.variables.length - VISIBLE_VARIABLES}</span>}
          </span>
        )
        : <span className="text-muted-foreground">无</span>),
    },
    { key: 'version', header: '版本', width: 88, sortable: true, hideOnMobile: true, cell: (r) => <span className="tabular-nums">v{r.version}</span> },
    { key: 'agents_count', header: '智能体', width: 78, align: 'right', hideOnMobile: true, cell: (r) => <CountCell count={r.agents_count} to={`/agents?prompt_template_id=${r.id}`} /> },
    { key: 'updated_at', header: '更新', width: 112, sortable: true, hideOnMobile: true, cell: (r) => <UpdatedCell at={r.updated_at} by={r.created_by_username} /> },
    {
      key: 'actions', header: '操作', width: 126, pinRight: true,
      cell: (r) => (
        <RowActions
          actions={[{ key: 'edit', label: '编辑', icon: <Pencil />, onSelect: () => onEdit(r) }]}
          more={[
            { key: 'debug', label: '调试', icon: <MessagesSquare />, to: `/prompt-templates/${r.id}/debug` },
            // 仍被智能体绑定时后端 409，提示里带绑定数
            { key: 'delete', label: '删除', icon: <Trash2 />, danger: true, confirm: `删除模板「${r.name}」？仍被智能体绑定时会被拒绝。`, onSelect: () => onDelete(r) },
          ]}
        />
      ),
    },
  ]
}
