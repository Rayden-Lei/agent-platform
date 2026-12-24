import { KeyRound, Trash2, UserCog } from 'lucide-react'
import type { UserRow } from '../../api'
import type { DataColumn } from '../table/DataTable'
import RowActions from '../table/RowActions'
import { NameCell } from '../table/cells'
import Badge from '../ui/Badge'
import EnableSwitch from '../common/EnableSwitch'
import StatusTag from '../common/StatusTag'
import TimeCell from '../common/TimeCell'

interface Options {
  meId?: number
  onOpen: (u: UserRow) => void
  onToggle: (u: UserRow) => Promise<unknown>
  onEdit: (u: UserRow) => void
  onResetPassword: (u: UserRow) => void
  onDelete: (u: UserRow) => void
}

// 用户列表列定义：对自己的账号禁止停用 / 删除（服务端同样拒绝，这里只是不给误操作入口）。
// 删除只负责打开确认弹窗（DeleteUserDialog）：能不能删由服务端的影响预览说了算，
// 前端不自己猜 —— 有使用记录的用户只能停用（docs/15 OP-13）。
export function buildUserColumns({ meId, onOpen, onToggle, onEdit, onResetPassword, onDelete }: Options): DataColumn<UserRow>[] {
  return [
    {
      key: 'username', header: '用户名', sortable: true, primary: true, minWidth: 220,
      cell: (r) => (
        <NameCell name={r.username} onOpen={() => onOpen(r)}
          after={<>
            {r.id === meId && <span className="shrink-0 text-[12px] font-normal text-muted-foreground">我</span>}
            {/* 重置密码或首次登录后还没改密：该账号除改密外调任何接口都 403（docs/15 OP-04） */}
            {r.must_change_password && <Badge tone="warning" title="下次登录必须先修改密码">待改密</Badge>}
          </>} />
      ),
    },
    { key: 'role', header: '角色', width: 130, sortable: true, cell: (r) => <StatusTag domain="role" value={r.role} /> },
    { key: 'created_at', header: '创建时间', width: 180, sortable: true, hideOnMobile: true, cell: (r) => <TimeCell value={r.created_at} /> },
    { key: 'updated_at', header: '更新时间', width: 180, hideOnMobile: true, cell: (r) => <TimeCell value={r.updated_at} /> },
    {
      key: 'status', header: '启用', width: 80,
      cell: (r) => (r.id === meId
        ? <span title="不能停用自己"><EnableSwitch checked={r.is_active} disabled onToggle={() => Promise.resolve()} /></span>
        : <EnableSwitch checked={r.is_active} onToggle={() => onToggle(r)} />),
    },
    {
      key: 'actions', header: '操作', width: 138, pinRight: true,
      cell: (r) => (
        <RowActions
          actions={[{ key: 'role', label: '改角色', icon: <UserCog />, onSelect: () => onEdit(r) }]}
          more={[
            { key: 'password', label: '重置密码', icon: <KeyRound />, onSelect: () => onResetPassword(r) },
            { key: 'delete', label: '删除', icon: <Trash2 />, danger: true, disabled: r.id === meId, title: r.id === meId ? '不能删除自己' : undefined, onSelect: () => onDelete(r) },
          ]}
        />
      ),
    },
  ]
}
