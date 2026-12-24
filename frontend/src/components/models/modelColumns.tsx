import { Pencil, Trash2, Zap } from 'lucide-react'
import type { ModelBreakerStatus, ModelDefaults, ModelRow, ModelUsageRow } from '../../api'
import type { DataColumn } from '../table/DataTable'
import RowActions from '../table/RowActions'
import { CountCell, Dash, NameCell, StackCell, UpdatedCell } from '../table/cells'
import Badge from '../ui/Badge'
import EnableSwitch from '../common/EnableSwitch'
import StatusTag from '../common/StatusTag'
import { capabilityLabel } from '../../constants/modelCapabilities'
import { compactNumber, formatCost } from '../../utils/format'

interface Options {
  breakers: Record<number, ModelBreakerStatus>
  usage: Record<number, ModelUsageRow>
  defaults?: ModelDefaults | null
  testingId: number | null
  canManage: boolean
  onOpen: (model: ModelRow) => void
  onToggle: (model: ModelRow) => Promise<unknown>
  onTest: (model: ModelRow) => void
  onEdit: (model: ModelRow) => void
  onDelete: (model: ModelRow) => void
}

// 熔断标签：open 显示重试倒计时，half_open 表示正在放行探测请求
export function BreakerTag({ breaker }: { breaker: ModelBreakerStatus | { state: string; consecutive_failures: number; retry_after_seconds: number } | null | undefined }) {
  if (!breaker || breaker.state === 'closed') return null
  return (
    <span
      className="inline-flex items-center gap-1"
      title={`连续失败 ${breaker.consecutive_failures} 次；连通测试成功后立即恢复`}
    >
      <StatusTag domain="breaker" value={breaker.state} />
      {breaker.state === 'open' && <span className="text-[12px]" style={{ color: 'var(--fg-subtle)' }}>{breaker.retry_after_seconds}s 后重试</span>}
    </span>
  )
}

// 价格列：元 / 百万 token，未配置显示"-"并提示成本统计不可用
export function priceText(input: number | null, output: number | null): string {
  if (input === null && output === null) return '-'
  return `${input ?? '-'} / ${output ?? '-'}`
}

// 模型列表列定义：名称打开抽屉，上游模型名在名称下面；状态列为启停开关 + 熔断标签；近 7 天用量来自 /stats/models。
export function buildModelColumns({ breakers, usage, defaults, testingId, canManage, onOpen, onToggle, onTest, onEdit, onDelete }: Options): DataColumn<ModelRow>[] {
  const isDefault = (r: ModelRow, role: 'default_chat_model' | 'system_task_model') =>
    (role === 'default_chat_model' ? defaults?.default_chat_model : defaults?.system_task_model)?.id === r.id
  return [
    {
      key: 'name', header: '名称', sortable: true, primary: true, minWidth: 196,
      cell: (r) => (
        <NameCell name={r.name} onOpen={() => onOpen(r)} description={r.model_name}
          after={<>
            {isDefault(r, 'default_chat_model') && <Badge tone="accent" title="新建智能体时预选它">默认对话</Badge>}
            {isDefault(r, 'system_task_model') && <Badge tone="info" title="对话摘要与检索改写用它">系统任务</Badge>}
          </>} />
      ),
    },
    { key: 'provider', header: '提供商', width: 104, sortable: true, hideOnMobile: true, cell: (r) => <StatusTag domain="provider" value={r.provider} /> },
    {
      key: 'capabilities', header: '能力', width: 136, hideOnMobile: true,
      cell: (r) => (r.capabilities.length
        ? <span className="inline-flex flex-wrap gap-1">{r.capabilities.map((c) => <Badge key={c} tone="info">{capabilityLabel(c)}</Badge>)}</span>
        : <Dash />),
    },
    {
      key: 'price', header: '价格 输入 / 输出', width: 118, align: 'right', hideOnMobile: true,
      cell: (r) => (r.price_input === null && r.price_output === null
        ? <Badge tone="warning" title="未配置价格，运行成本按 0 计">未配置</Badge>
        : <StackCell sub="元 / 百万 token"><span className="tabular-nums">{priceText(r.price_input, r.price_output)}</span></StackCell>),
    },
    {
      key: 'usage', header: '近 7 天用量', width: 124, align: 'right', hideOnMobile: true,
      cell: (r) => {
        const u = usage[r.id]
        if (!u?.total) return <Dash />
        return <StackCell sub={<span title={`${u.total_tokens.toLocaleString()} token`}>{compactNumber(u.total_tokens)} · {formatCost(u.cost)}</span>}><span className="tabular-nums">{u.total} 次</span></StackCell>
      },
    },
    { key: 'agents_count', header: '智能体', width: 70, align: 'right', hideOnMobile: true, cell: (r) => <CountCell count={r.agents_count} to={`/agents?model_id=${r.id}`} /> },
    { key: 'updated_at', header: '更新', width: 96, sortable: true, hideOnMobile: true, cell: (r) => <UpdatedCell at={r.updated_at} by={r.created_by_username} /> },
    {
      key: 'status', header: '启用', width: 96,
      cell: (r) => (
        <span className="inline-flex flex-wrap items-center gap-1.5">
          <EnableSwitch checked={r.is_enabled} disabled={!canManage} onToggle={() => onToggle(r)} />
          <BreakerTag breaker={breakers[r.id]} />
        </span>
      ),
    },
    {
      key: 'actions', header: '操作', width: 126, pinRight: true,
      cell: (r) => (
        <RowActions
          actions={[{ key: 'test', label: testingId === r.id ? '测试中…' : '测试', icon: <Zap />, disabled: testingId === r.id, onSelect: () => onTest(r) }]}
          more={[
            { key: 'edit', label: '编辑', icon: <Pencil />, disabled: !canManage, onSelect: () => onEdit(r) },
            { key: 'delete', label: '删除', icon: <Trash2 />, danger: true, disabled: !canManage, confirm: `删除模型「${r.name}」？绑定了它的智能体将无法对话。`, onSelect: () => onDelete(r) },
          ]}
        />
      ),
    },
  ]
}
