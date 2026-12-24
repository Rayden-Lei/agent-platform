import { CalendarClock, KeyRound, Pencil, Trash2 } from 'lucide-react'
import type { ApiKeyRow } from '../../api'
import type { DataColumn } from '../table/DataTable'
import RowActions from '../table/RowActions'
import { Dash, NameCell, StackCell } from '../table/cells'
import Badge from '../ui/Badge'
import EnableSwitch from '../common/EnableSwitch'
import TimeCell from '../common/TimeCell'
import { formatDate } from '../../utils/time'
import { ExpiredBadge, QuotaCell, ScopeCell } from './apiKeyCells'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/shadcn/tooltip'

interface Options {
  isAdmin: boolean
  onOpen: (k: ApiKeyRow) => void
  onToggle: (k: ApiKeyRow) => Promise<unknown>
  onEdit: (k: ApiKeyRow) => void
  onDelete: (k: ApiKeyRow) => void
  onRotate: (k: ApiKeyRow) => void
}

// API Key 列表列定义：Key 只显示前缀；配额用进度条；admin 视角多一列归属。
// 配额、授权范围、过期徽章三件展示单元格在 ./apiKeyCells（详情抽屉、个人中心、发布渠道的小表也复用）。
export function buildApiKeyColumns({ isAdmin, onOpen, onToggle, onEdit, onDelete, onRotate }: Options): DataColumn<ApiKeyRow>[] {
  return [
    { key: 'name', header: '名称', primary: true, sortable: true, minWidth: 170, cell: (r) => <NameCell name={r.name} onOpen={() => onOpen(r)} description={`${r.key_prefix}…`} /> },
    ...(isAdmin ? [{ key: 'username', header: '归属', width: 88, hideOnMobile: true, cell: (r: ApiKeyRow) => r.username || <Dash /> }] : []),
    { key: 'scope', header: '授权范围', width: 150, hideOnMobile: true, cell: (r) => <ScopeCell scope={r.scope} /> },
    { key: 'quota', header: '已用 / 配额', width: 130, cell: (r) => <QuotaCell used={r.used} quota={r.quota} /> },
    {
      key: 'limits', header: '来源 / 限速', width: 116, hideOnMobile: true,
      cell: (r) => (
        <StackCell sub={r.rate_limit_per_minute === 0 ? '默认限速' : `${r.rate_limit_per_minute} 次 / 分钟`}>
          {r.allowed_ips.length === 0 ? '不限来源' : (
            <Tooltip>
              <TooltipTrigger asChild><span><Badge tone="neutral">{r.allowed_ips.length} 条来源</Badge></span></TooltipTrigger>
              <TooltipContent className="whitespace-pre-line font-mono">{r.allowed_ips.join('\n')}</TooltipContent>
            </Tooltip>
          )}
        </StackCell>
      ),
    },
    {
      key: 'expires_at', header: '有效期', width: 112, hideOnMobile: true,
      // 停用与过期是两件事，可以同时成立：启用列的开关表达 is_enabled，这里表达 is_expired
      cell: (r) => {
        if (!r.expires_at) return <span className="text-muted-foreground">永不过期</span>
        return r.is_expired ? <ExpiredBadge expiresAt={r.expires_at} /> : <span className="tabular-nums">{formatDate(r.expires_at)}</span>
      },
    },
    {
      key: 'last_used_at', header: '最后使用', width: 124, sortable: true, hideOnMobile: true,
      cell: (r) => <StackCell sub={<><TimeCell value={r.created_at} mode="relative" />创建</>}>{r.last_used_at ? <TimeCell value={r.last_used_at} mode="relative" /> : '还没用过'}</StackCell>,
    },
    { key: 'status', header: '启用', width: 70, cell: (r) => <EnableSwitch checked={r.is_enabled} onToggle={() => onToggle(r)} /> },
    {
      key: 'actions', header: '操作', width: 152, pinRight: true,
      // 过期的 Key 照样能编辑、轮换、删除：轮换只换明文，服务端原样保留 expires_at，轮换完还是过期的；
      // 唯一能救活它的是编辑里的有效期，所以过期时把按钮叫「改有效期」，修复路径一眼可见。
      cell: (r) => (
        <RowActions
          actions={[r.is_expired
            ? { key: 'edit', label: '改有效期', icon: <CalendarClock />, onSelect: () => onEdit(r) }
            : { key: 'edit', label: '编辑', icon: <Pencil />, onSelect: () => onEdit(r) }]}
          more={[
            { key: 'rotate', label: '轮换密钥', icon: <KeyRound />, onSelect: () => onRotate(r) },
            { key: 'delete', label: '删除', icon: <Trash2 />, danger: true, confirm: `删除 API Key「${r.name}」？使用它的调用会立即失效，无法恢复。`, onSelect: () => onDelete(r) },
          ]}
        />
      ),
    },
  ]
}
