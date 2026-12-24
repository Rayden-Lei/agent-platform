import { Pencil, Trash2 } from 'lucide-react'
import type { SkillRow } from '../../api'
import type { DataColumn } from '../table/DataTable'
import RowActions from '../table/RowActions'
import { CodeCell, CountCell, NameCell } from '../table/cells'
import Badge from '../ui/Badge'
import EnableSwitch from '../common/EnableSwitch'
import TimeCell from '../common/TimeCell'

interface Options {
  onOpen: (skill: SkillRow) => void
  onToggle: (skill: SkillRow) => Promise<unknown>
  onEdit: (skill: SkillRow) => void
  onDelete: (skill: SkillRow) => void
}

// 技能列表列定义：显示名打开详情抽屉，描述（模型据此判断要不要加载）在下面；
// name 是模型 load_skill 唯一能传的标识，用等宽小号字单独成列；常驻 / 按需是「正文进不进每轮提示词」的分野。
export function buildSkillColumns({ onOpen, onToggle, onEdit, onDelete }: Options): DataColumn<SkillRow>[] {
  return [
    { key: 'display_name', header: '显示名', sortable: true, primary: true, minWidth: 300, cell: (r) => <NameCell name={r.display_name} onOpen={() => onOpen(r)} description={r.description} /> },
    { key: 'name', header: '标识', width: 170, hideOnMobile: true, cell: (r) => <CodeCell value={r.name} title={`${r.name}：模型调用 load_skill 时唯一能传的标识`} /> },
    {
      key: 'always_on', header: '加载方式', width: 96, hideOnMobile: true,
      cell: (r) => (r.always_on
        ? <Badge tone="accent" title="正文每轮都进系统提示词">常驻</Badge>
        : <Badge tone="neutral" title="只在「可用技能」目录里露 name 与描述，模型需要时才加载正文">按需</Badge>),
    },
    { key: 'version', header: '版本', width: 88, sortable: true, hideOnMobile: true, cell: (r) => <span className="tabular-nums">v{r.version}</span> },
    // 智能体列表不支持按技能筛选，这里只显示数量，不做跳转
    { key: 'agents_count', header: '智能体', width: 78, align: 'right', hideOnMobile: true, cell: (r) => <CountCell count={r.agents_count} title={r.agents_count ? `${r.agents_count} 个智能体绑定了该技能` : undefined} /> },
    { key: 'updated_at', header: '更新', width: 112, sortable: true, hideOnMobile: true, cell: (r) => <TimeCell value={r.updated_at} mode="relative" /> },
    { key: 'is_enabled', header: '启用', width: 70, cell: (r) => <EnableSwitch checked={r.is_enabled} onToggle={() => onToggle(r)} /> },
    {
      key: 'actions', header: '操作', width: 126, pinRight: true,
      cell: (r) => (
        <RowActions
          actions={[{ key: 'edit', label: '编辑', icon: <Pencil />, onSelect: () => onEdit(r) }]}
          // 仍被智能体绑定时后端 409，提示里带绑定数
          more={[{ key: 'delete', label: '删除', icon: <Trash2 />, danger: true, confirm: `删除技能「${r.display_name}」？仍被智能体绑定时会被拒绝。`, onSelect: () => onDelete(r) }]}
        />
      ),
    },
  ]
}
