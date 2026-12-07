import { useMemo, useState, type ReactNode } from 'react'
import { KeyRound, UserCog } from 'lucide-react'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/shadcn/tabs'
import { Skeleton } from '@/components/shadcn/skeleton'
import { getUser, listAuditLogs, type AuditLogRow, type UserRow } from '../../api'
import { useAsyncData } from '../../hooks/useAsyncData'
import { usePagedList } from '../../hooks/usePagedList'
import EmptyState from '../common/EmptyState'
import ErrorState from '../common/ErrorState'
import StatusTag from '../common/StatusTag'
import TimeCell from '../common/TimeCell'
import DataTable, { type DataColumn } from '../table/DataTable'
import Drawer from '../ui/Drawer'
import Button from '../ui/Button'
import { auditSummary } from './auditColumns'
import UserLoginsTab from './UserLoginsTab'
import UserResourcesTab from './UserResourcesTab'
import UserUsageTab from './UserUsageTab'

// 用户详情抽屉（docs/15 OP-13）：资料 / 最近登录 / 近 30 天用量 / 名下资源 / 审计记录 五个页签。
// 页签激活才请求（Radix 只挂载当前页签的内容）；每个页签三态互斥（加载 / 空 / 错误）。
interface Props { user: UserRow | null; onClose: () => void; onEdit: (u: UserRow) => void; onResetPassword: (u: UserRow) => void }

// 详情字段：标签在上、值在下（替代 antd Descriptions 的表格块，窄屏也不会挤成一团）
function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <dt className="text-[12px] text-muted-foreground">{label}</dt>
      <dd className="m-0 mt-1 text-[13px] text-foreground">{children}</dd>
    </div>
  )
}

// 页签加载中的骨架：加载中不显示"暂无数据"（三态互斥，docs/07 第 4 节）
function TabSkeleton() {
  return (
    <div className="flex flex-col gap-2">
      <Skeleton className="h-4 w-40" />
      <Skeleton className="h-4 w-full" />
      <Skeleton className="h-4 w-2/3" />
    </div>
  )
}

export default function UserDrawer({ user, onClose, onEdit, onResetPassword }: Props) {
  const [tab, setTab] = useState('profile')
  const id = user?.id ?? 0
  // 换了用户（关掉抽屉再打开另一个人）：页签回到资料页。抽屉本身不卸载（要保留关闭动画），
  // 不重置的话会停在上一个人的页签上；审计列表见下面 activate，切过去时总按新用户重新取。
  const [shownId, setShownId] = useState(id)
  if (id && id !== shownId) {
    setShownId(id)
    setTab('profile')
  }
  // 资料页用列表项已有的字段，不必等详情接口；最近登录 / 用量 / 名下资源三个页签才需要它。
  // auto 跟着页签走：切到那三个页签才发请求（deps 变了也会重新取，换用户不会串上一家的数据）。
  const needsDetail = tab === 'logins' || tab === 'usage' || tab === 'resources'
  const detail = useAsyncData(() => getUser(id), [id], { auto: !!user && needsDetail, errorText: '加载用户详情失败' })
  const d = detail.data
  const filters = useMemo(() => ({ username: user?.username }), [user?.username])
  const logs = usePagedList<AuditLogRow>(listAuditLogs, { filters, pageSize: 10, auto: false })
  const columns = useMemo<DataColumn<AuditLogRow>[]>(() => [
    { key: 'created_at', header: '时间', width: 150, cell: (r) => <TimeCell value={r.created_at} /> },
    { key: 'action', header: '操作', width: 90, cell: (r) => <StatusTag domain="auditAction" value={r.action} /> },
    {
      key: 'resource', header: '资源', width: 100,
      cell: (r) => (
        <span className="inline-flex items-center gap-1">
          <StatusTag domain="auditResource" value={r.resource} />
          {r.resource_id !== null && <span className="text-[12px] text-muted-foreground">#{r.resource_id}</span>}
        </span>
      ),
    },
    { key: 'detail', header: '摘要', cell: (r) => <span className="truncate">{auditSummary(r.detail)}</span> },
    { key: 'ip', header: 'IP', width: 110, cell: (r) => (r.ip ? <span className="font-mono text-[12px]">{r.ip}</span> : <span className="text-muted-foreground">-</span>) },
  ], [])

  // 审计页签激活才加载列表（详情接口由上面的 auto 按页签控制）。每次切过来都重新取第一页：
  // 只在"列表为空"时取的话，换了用户后列表里还是上一个人的记录（2026-12-07 审查发现）
  const activate = (key: string) => {
    setTab(key)
    if (key === 'audit' && !logs.loading) logs.load(1, logs.pageSize)
  }

  return (
    <Drawer
      open={!!user}
      width={720}
      title={user ? `用户：${user.username}` : ''}
      onClose={onClose}
    >
      {user && (
        <Tabs value={tab} onValueChange={activate} className="gap-3">
          <TabsList variant="line" className="w-full justify-start">
            <TabsTrigger value="profile" className="flex-none px-2.5">资料</TabsTrigger>
            <TabsTrigger value="logins" className="flex-none px-2.5">最近登录</TabsTrigger>
            <TabsTrigger value="usage" className="flex-none px-2.5">近 30 天用量</TabsTrigger>
            <TabsTrigger value="resources" className="flex-none px-2.5">名下资源</TabsTrigger>
            <TabsTrigger value="audit" className="flex-none px-2.5">审计记录</TabsTrigger>
          </TabsList>

          <TabsContent value="profile" className="flex flex-col gap-4">
            {/* 窄屏单列：两列时每格只剩一百多像素，时间戳这类长值会折行成两三行 */}
            <dl className="m-0 grid grid-cols-1 gap-x-4 gap-y-3 rounded-lg border border-border bg-card p-3.5 sm:grid-cols-2">
              <Field label="用户名">{user.username}</Field>
              <Field label="角色"><StatusTag domain="role" value={user.role} /></Field>
              <Field label="状态"><StatusTag domain="enabled" value={user.is_active} /></Field>
              <Field label="创建时间"><TimeCell value={user.created_at} /></Field>
              <Field label="更新时间"><TimeCell value={user.updated_at} /></Field>
            </dl>
            <div className="flex flex-wrap items-center gap-2">
              <Button icon={<KeyRound className="size-3.5" />} onClick={() => onResetPassword(user)}>重置密码</Button>
              <Button variant="primary" icon={<UserCog className="size-3.5" />} onClick={() => onEdit(user)}>改角色</Button>
              <span className="text-[12px] text-muted-foreground">停用 / 删除在用户列表的操作列。</span>
            </div>
          </TabsContent>

          <TabsContent value="logins">
            {detail.error
              ? <ErrorState compact message={detail.error} onRetry={() => detail.reload()} />
              : detail.loading && !d
                ? <TabSkeleton />
                : <UserLoginsTab logins={d?.recent_logins ?? []} />}
          </TabsContent>

          <TabsContent value="usage">
            {detail.error
              ? <ErrorState compact message={detail.error} onRetry={() => detail.reload()} />
              : <UserUsageTab usage={d?.usage_30d ?? null} loading={detail.loading} />}
          </TabsContent>

          <TabsContent value="resources">
            {detail.error
              ? <ErrorState compact message={detail.error} onRetry={() => detail.reload()} />
              : detail.loading && !d
                ? <TabSkeleton />
                : <UserResourcesTab resources={d?.resources ?? []} />}
          </TabsContent>

          <TabsContent value="audit" className="flex flex-col gap-2">
            <h3 className="m-0 text-[13px] font-semibold text-foreground">最近操作（审计日志）</h3>
            <DataTable
              columns={columns}
              rows={logs.items}
              rowKey={(r) => r.id}
              loading={logs.loading}
              error={logs.error}
              empty={<EmptyState description="该用户还没有操作记录" />}
              onRetry={logs.reload}
              page={logs.page}
              pageSize={logs.pageSize}
              total={logs.total}
              onPageChange={logs.load}
            />
          </TabsContent>
        </Tabs>
      )}
    </Drawer>
  )
}
