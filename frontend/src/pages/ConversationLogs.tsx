import { useCallback, useMemo, useState } from 'react'
import { MessagesSquare } from 'lucide-react'
import { listConversationLogMessages, listConversationLogs, type ConversationLogRow } from '../api'
import { useAsyncData } from '../hooks/useAsyncData'
import { useOpenParam } from '../hooks/useOpenParam'
import { usePagedList } from '../hooks/usePagedList'
import { useQueryState } from '../hooks/useQueryState'
import EmptyState from '../components/common/EmptyState'
import ConversationLogDrawer from '../components/conversationLogs/ConversationLogDrawer'
import ConversationLogFilters, { type ConversationLogFilterValues } from '../components/conversationLogs/ConversationLogFilters'
import { buildConversationLogColumns } from '../components/conversationLogs/conversationLogColumns'
import ListPage from '../components/layout/ListPage'
import PageHeader from '../components/layout/PageHeader'
import DataTable from '../components/table/DataTable'
import { useAuth } from '../store/auth'

const DEFAULTS: ConversationLogFilterValues = {
  q: undefined, channel: undefined, kind: undefined, target_id: undefined, user_id: undefined, end_user: undefined, created_from: undefined, created_to: undefined,
}

// 对话日志（docs/15 PB-09）：管理面审阅全部渠道的会话——界面、API Key、分享访客。点行在抽屉里只读回放；
// 查看他人会话服务端会写审计，所以消息只在点开时取，不预取、不轮询。
export default function ConversationLogs() {
  const [filters, setFilters, resetFilters] = useQueryState(DEFAULTS)
  // 开发者只看得到自己相关的会话（docs/15 D-14，由后端收窄），页头说清范围，免得以为数据丢了
  const isAdmin = useAuth((s) => s.user?.role) === 'admin'
  // 手改链接只留了 target_id 没有 kind 时后端 400（不知道比哪一列），这里先去掉
  const effectiveFilters = useMemo(() => (filters.target_id && !filters.kind ? { ...filters, target_id: undefined } : filters), [filters])
  const list = usePagedList<ConversationLogRow>(listConversationLogs, { filters: effectiveFilters, syncUrl: true })

  // 关闭时只收起、不清 current：抽屉有退场动画，清掉会让标题与内容在动画里闪成空白
  const [current, setCurrent] = useState<{ id: number; row?: ConversationLogRow } | null>(null)
  const [open, setOpen] = useState(false)
  const show = useCallback((id: number, row?: ConversationLogRow) => { setCurrent({ id, row }); setOpen(true) }, [])
  useOpenParam(show)
  const currentId = current?.id ?? null
  // 结果带上会话编号：换会话的第一帧里 hook 还留着上一个会话的消息，编号对不上就当作还没加载
  const detail = useAsyncData(
    async () => ({ id: currentId, rows: await listConversationLogMessages(currentId as number) }),
    [currentId, open], { auto: open && currentId !== null, errorText: '加载会话消息失败' },
  )

  const columns = useMemo(() => buildConversationLogColumns({
    onOpen: (row) => show(row.id, row),
    onPickUser: (userId) => setFilters({ user_id: String(userId) }),
    onPickEndUser: (endUser) => setFilters({ end_user: endUser }),
  }), [setFilters, show])
  const userName = list.items.find((r) => String(r.user_id) === filters.user_id)?.username

  return (
    <ListPage
      header={<PageHeader icon={<MessagesSquare />} title="对话日志" description={`${isAdmin ? '全部渠道的会话' : '你创建的智能体与工作流收到的、以及你自己发起的会话'}：用户问了什么、回答得怎么样。查看他人会话会记入审计日志。`} />}
      filters={<ConversationLogFilters values={filters} onChange={setFilters} onReset={resetFilters} onRefresh={list.reload} loading={list.loading} userName={userName} />}
    >
      <DataTable
        columns={columns}
        rows={list.items}
        rowKey={(r) => r.id}
        loading={list.loading}
        error={list.error}
        empty={<EmptyState description="当前筛选下没有会话。界面对话、API Key 调用与分享访客的会话都会出现在这里。" />}
        onRetry={list.reload}
        page={list.page}
        pageSize={list.pageSize}
        total={list.total}
        onPageChange={list.load}
        onRowClick={(r) => show(r.id, r)}
      />
      <ConversationLogDrawer
        open={open}
        conversationId={currentId}
        row={current?.row}
        messages={detail.data?.id === currentId ? detail.data.rows : null}
        error={detail.loading ? null : detail.error}
        onRetry={() => detail.reload()}
        onClose={() => setOpen(false)}
      />
    </ListPage>
  )
}
