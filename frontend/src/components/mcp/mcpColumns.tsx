import { Pencil, RefreshCw, Trash2 } from 'lucide-react'
import type { McpServerRow } from '../../api'
import type { DataColumn } from '../table/DataTable'
import RowActions from '../table/RowActions'
import { CodeCell, CountCell, NameCell } from '../table/cells'
import Badge from '../ui/Badge'
import EnableSwitch from '../common/EnableSwitch'
import TimeCell from '../common/TimeCell'

interface Options {
  onOpen: (server: McpServerRow) => void
  onToggle: (server: McpServerRow) => Promise<unknown>
  onSync: (server: McpServerRow) => void
  onEdit: (server: McpServerRow) => void
  onDelete: (server: McpServerRow) => void
  /** 正在同步的服务器 id：同步要连远端，慢的时候按钮要能看出在跑 */
  syncingId: number | null
}

// MCP 服务器列表列定义。
// 三件事必须在列表上看得见：同步过几个工具、上次同步是否失败、服务器本身是否停用。
// 失败原因放悬停提示，单元格只放一个"同步失败"徽章 —— 外部报错常常几百字，铺开会把行撑高。
export function buildMcpColumns({ onOpen, onToggle, onSync, onEdit, onDelete, syncingId }: Options): DataColumn<McpServerRow>[] {
  return [
    { key: 'name', header: '名称', sortable: true, primary: true, minWidth: 220, cell: (r) => <NameCell name={r.name} onOpen={() => onOpen(r)} description={r.description} /> },
    { key: 'url', header: '地址', minWidth: 260, hideOnMobile: true, cell: (r) => <CodeCell value={r.url} /> },
    { key: 'transport', header: '传输', width: 80, hideOnMobile: true, cell: (r) => <Badge tone="neutral">{r.transport === 'sse' ? 'SSE' : 'HTTP'}</Badge> },
    // 0 个工具时提示"还没同步过"，否则会以为是坏了
    { key: 'tools_count', header: '工具', width: 70, align: 'right', cell: (r) => <CountCell count={r.tools_count} title={r.tools_count ? `已同步 ${r.tools_count} 个远端工具` : '还没有同步过，点操作里的「同步」'} /> },
    {
      key: 'last_synced_at', header: '上次同步', width: 120, hideOnMobile: true,
      cell: (r) => {
        if (r.last_error) return <Badge tone="danger" title={r.last_error}>同步失败</Badge>
        return r.last_synced_at ? <TimeCell value={r.last_synced_at} mode="relative" /> : <span className="text-muted-foreground">从未同步</span>
      },
    },
    { key: 'is_enabled', header: '启用', width: 70, cell: (r) => <EnableSwitch checked={r.is_enabled} onToggle={() => onToggle(r)} /> },
    {
      key: 'actions', header: '操作', width: 136, pinRight: true,
      cell: (r) => (
        <RowActions
          actions={[{ key: 'sync', label: syncingId === r.id ? '同步中…' : '同步', icon: <RefreshCw />, disabled: !r.is_enabled || syncingId === r.id, title: r.is_enabled ? undefined : '启用后才能同步', onSelect: () => onSync(r) }]}
          more={[
            { key: 'edit', label: '编辑', icon: <Pencil />, onSelect: () => onEdit(r) },
            // 删除服务器不删工具：工具保留但全部停用，避免破坏智能体的 tool_ids 引用
            { key: 'delete', label: '删除', icon: <Trash2 />, danger: true, confirm: `删除服务器「${r.name}」？它同步出的工具会保留但全部停用。`, onSelect: () => onDelete(r) },
          ]}
        />
      ),
    },
  ]
}
