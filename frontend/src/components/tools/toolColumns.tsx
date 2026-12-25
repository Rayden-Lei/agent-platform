import { FlaskConical, Pencil, Plug, Trash2 } from 'lucide-react'
import { Link } from 'react-router-dom'
import type { ToolRow } from '../../api'
import type { DataColumn } from '../table/DataTable'
import RowActions from '../table/RowActions'
import { CodeCell, CountCell, NameCell, StackCell } from '../table/cells'
import Badge from '../ui/Badge'
import EnableSwitch from '../common/EnableSwitch'
import StatusTag from '../common/StatusTag'

interface Options {
  canManage: boolean
  onOpen: (tool: ToolRow) => void
  onOpenCalls: (tool: ToolRow) => void
  onToggle: (tool: ToolRow) => Promise<unknown>
  onTest: (tool: ToolRow) => void
  onEdit: (tool: ToolRow) => void
  onDelete: (tool: ToolRow) => void
}

export const paramCount = (r: ToolRow) => Object.keys(r.config?.parameters?.properties || {}).length

// 请求列：HTTP 工具显示方法与地址；MCP 工具的地址在服务器那一行上，这里显示远端工具原名（tools/call 时用它）
function RequestCell({ tool }: { tool: ToolRow }) {
  if (tool.type === 'builtin') return <span className="text-muted-foreground">服务内置实现</span>
  const isHttp = tool.type === 'http'
  return (
    <span className="flex min-w-0 items-center gap-1.5">
      {isHttp && <Badge tone="info">{(tool.config?.method || 'POST').toUpperCase()}</Badge>}
      <CodeCell value={isHttp ? tool.config?.url : tool.remote_name} />
    </span>
  )
}

// 近 7 天调用次数，有没成功的在下面标红；点开直接看调用记录
function RecentCalls({ tool, onOpen }: { tool: ToolRow; onOpen: () => void }) {
  if (!tool.calls_7d) return <CountCell count={0} title="近 7 天没有正式调用" />
  return (
    <StackCell sub={tool.calls_7d_failed ? <span className="text-destructive">{tool.calls_7d_failed} 次未成功</span> : undefined}>
      <button type="button" title="查看调用记录" className="tabular-nums text-primary hover:underline" onClick={(e) => { e.stopPropagation(); onOpen() }}>
        {tool.calls_7d.toLocaleString()}
      </button>
    </StackCell>
  )
}

// 工具列表列定义：名称打开抽屉，描述在名称下面；未声明参数的 HTTP 工具模型只能空参调用，标黄提醒。
export function buildToolColumns({ canManage, onOpen, onOpenCalls, onToggle, onTest, onEdit, onDelete }: Options): DataColumn<ToolRow>[] {
  return [
    { key: 'name', header: '名称', sortable: true, primary: true, minWidth: 260, cell: (r) => <NameCell name={r.name} onOpen={() => onOpen(r)} description={r.description} after={r.group_name && <Badge title={`分组：${r.group_name}`}>{r.group_name}</Badge>} /> },
    {
      key: 'type', header: '类型', width: 180, sortable: true,
      cell: (r) => (
        <span className="inline-flex flex-wrap items-center gap-1">
          <StatusTag domain="toolType" value={r.type} />
          {/* MCP 工具要能看出它属于哪个服务器：同一平台可以登记多个，光看名字分不清 */}
          {r.type === 'mcp' && (
            r.mcp_server_name
              ? <Link to={`/mcp-servers?open=${r.mcp_server_id}`} onClick={(e) => e.stopPropagation()} className="text-[12px] text-primary hover:underline">{r.mcp_server_name}</Link>
              : <Badge tone="danger" title="来源服务器已被删除，这个工具不会再被调用">服务器已删除</Badge>
          )}
          {r.type === 'http' && !paramCount(r) && <Badge tone="warning" title="模型只能不带参数调用它">未声明参数</Badge>}
          {r.type !== 'builtin' && paramCount(r) > 0 && <span className="text-[12px] text-muted-foreground">{paramCount(r)} 个参数</span>}
        </span>
      ),
    },
    { key: 'request', header: '请求', minWidth: 220, hideOnMobile: true, cell: (r) => <RequestCell tool={r} /> },
    { key: 'timeout', header: '超时', width: 70, align: 'right', hideOnMobile: true, cell: (r) => <span className="tabular-nums">{r.timeout} s</span> },
    { key: 'agents_count', header: '智能体', width: 78, align: 'right', hideOnMobile: true, cell: (r) => <CountCell count={r.agents_count} to={`/agents?tool_id=${r.id}`} /> },
    { key: 'calls_7d', header: '近 7 天', width: 96, align: 'right', hideOnMobile: true, cell: (r) => <RecentCalls tool={r} onOpen={() => onOpenCalls(r)} /> },
    { key: 'status', header: '启用', width: 70, cell: (r) => <EnableSwitch checked={r.is_enabled} disabled={!canManage} onToggle={() => onToggle(r)} /> },
    {
      key: 'actions', header: '操作', width: 126, pinRight: true,
      cell: (r) => (
        <RowActions
          actions={[{ key: 'test', label: '测试', icon: <FlaskConical />, onSelect: () => onTest(r) }]}
          more={[
            // MCP 工具的地址、凭据、白名单都在服务器那一行上，这里的表单会整体覆盖 config，
            // 把同步来的参数声明冲掉 —— 所以不给编辑，只给跳到连接器的入口
            r.type === 'mcp'
              ? !!r.mcp_server_id && { key: 'server', label: '去连接器', icon: <Plug />, to: `/mcp-servers?open=${r.mcp_server_id}` }
              : { key: 'edit', label: '编辑', icon: <Pencil />, disabled: !canManage, onSelect: () => onEdit(r) },
            { key: 'delete', label: '删除', icon: <Trash2 />, danger: true, disabled: !canManage, confirm: `删除工具「${r.name}」？绑定了它的智能体会失去这项能力。`, onSelect: () => onDelete(r) },
          ]}
        />
      ),
    },
  ]
}
