import { useMemo, useState } from 'react'
import { toast } from 'sonner'
import { KeyRound, Plus } from 'lucide-react'
import { batchApiKeys, deleteApiKey, listApiKeys, listUsers, OPTIONS_PAGE, rotateApiKey, toggleApiKey, type ApiKeyRow } from '../api'
import { useAuth } from '../store/auth'
import { usePagedList } from '../hooks/usePagedList'
import { useQueryState } from '../hooks/useQueryState'
import { useBatchAction } from '../hooks/useBatchAction'
import { useOpenParam } from '../hooks/useOpenParam'
import { useAsyncData } from '../hooks/useAsyncData'
import { useApiKeyScopeOptions } from '../hooks/useApiKeyScopeOptions'
import ListPage from '../components/layout/ListPage'
import PageHeader from '../components/layout/PageHeader'
import FilterBar from '../components/layout/FilterBar'
import SearchInput from '../components/common/SearchInput'
import EmptyState from '../components/common/EmptyState'
import BatchActionBar from '../components/common/BatchActionBar'
import BatchResultModal from '../components/common/BatchResultModal'
import ApiKeyForm from '../components/admin/ApiKeyForm'
import ApiKeyDrawer from '../components/admin/ApiKeyDrawer'
import CreatedKeyModal from '../components/admin/CreatedKeyModal'
import { buildApiKeyColumns } from '../components/admin/apiKeyColumns'
import DataTable from '../components/table/DataTable'
import Button from '../components/ui/Button'
import { confirm } from '../components/ui/confirm'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/shadcn/select'
import { errorText } from '../utils/errors'

type Filters = { q?: string; is_enabled?: string; user_id?: string }
const DEFAULTS: Filters = { q: undefined, is_enabled: undefined, user_id: undefined }
const ENABLED_OPTIONS = [{ value: 'true', label: '启用' }, { value: 'false', label: '禁用' }]

// API Key 管理：筛选（admin 可按归属）/ 排序 / 启停开关 / 批量启停删除 / 详情抽屉；明文 key 只在生成时显示一次。
// developer 只看到本人创建的 Key（服务端按归属过滤），admin 看全部。
export default function ApiKeys() {
  const isAdmin = useAuth((s) => s.user?.role === 'admin')
  const [filters, setFilters, resetFilters] = useQueryState(DEFAULTS)
  const [formOpen, setFormOpen] = useState(false)
  const [editing, setEditing] = useState<ApiKeyRow | null>(null)
  // 一次性明文弹窗：created = 新生成的，rotated = 轮换出来的（文案要提示旧密钥已失效）
  const [createdKey, setCreatedKey] = useState<{ value: string; rotated: boolean } | null>(null)
  const [current, setCurrent] = useState<ApiKeyRow | null>(null)
  const owners = useAsyncData(() => (isAdmin ? listUsers(OPTIONS_PAGE) : Promise.resolve({ items: [] as { id: number; username: string }[] })), [isAdmin])
  const scopeOptions = useApiKeyScopeOptions(formOpen) // 授权范围的下拉，表单打开时才取
  const list = usePagedList<ApiKeyRow>(listApiKeys, { filters, selectable: true, syncUrl: true })
  const batch = useBatchAction(() => { list.clearSelection(); list.reload() })
  // 带 ?open= 跳进来时本页列表还没加载完；Key 没有单条详情接口，按 id 从第一页（100 条）里取
  useOpenParam((id) => {
    listApiKeys(OPTIONS_PAGE).then((page) => {
      const row = page.items.find((k) => k.id === id)
      if (row) setCurrent(row)
      else toast.warning('没有找到这个 Key，可能已删除')
    }).catch((e) => toast.error(errorText(e, '加载 API Key 失败')))
  })

  const openCreate = () => { setEditing(null); setFormOpen(true) }
  const onToggle = async (k: ApiKeyRow) => { await toggleApiKey(k.id); list.reload() }
  const onDelete = async (k: ApiKeyRow) => {
    try { await deleteApiKey(k.id); list.reload() } catch (e) { toast.error(errorText(e, '删除失败')) }
  }
  // 抽屉里点编辑：先关抽屉再开表单，避免抽屉叠抽屉
  const onEdit = (k: ApiKeyRow) => { setCurrent(null); setEditing(k); setFormOpen(true) }
  // 轮换：旧明文立即失效（没有过渡期），所以必须先二次确认；成功后复用"只显示一次"的明文弹窗
  const onRotate = async (k: ApiKeyRow) => {
    const ok = await confirm({
      title: `轮换「${k.name}」的密钥？`,
      content: '会立刻换一把新明文：旧密钥立即失效，正在用它调用的系统会马上收到 401。名称、配额、授权范围、来源白名单、限速与有效期不变，累计用量保留。新明文只显示一次，关掉就拿不回来了。',
      okText: '轮换',
      danger: true,
    })
    if (!ok) return
    try {
      const res = await rotateApiKey(k.id)
      setCreatedKey({ value: res.key, rotated: true })
      // 抽屉正开着时同步刷新前缀：否则它显示的还是旧前缀，用户会以为轮换没生效。
      // 只合并 key_prefix 而不整体换成 res —— rotate 的响应不带 username（服务端传 None），整体替换会让"归属"变成 '-'。
      setCurrent((c) => (c && c.id === k.id ? { ...c, key_prefix: res.key_prefix } : c))
      list.reload()
    } catch (e) { toast.error(errorText(e, '轮换失败')) }
  }
  const columns = useMemo(
    () => buildApiKeyColumns({ isAdmin, onOpen: setCurrent, onToggle, onEdit, onDelete, onRotate }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [isAdmin],
  )
  const empty = (
    <EmptyState description="还没有 API Key。生成后外部系统可用它调用对话与工作流接口。" action={{ label: '生成 Key', onClick: openCreate }} />
  )

  return (
    <ListPage
      header={
        <PageHeader
          icon={<KeyRound />}
          title="API Key 管理"
          description="外部调用凭据：配额、来源白名单与限速；明文只在生成时显示一次。"
          extra={<Button variant="primary" size="md" icon={<Plus />} onClick={openCreate}>生成 Key</Button>}
        />
      }
      filters={
        <FilterBar onReset={resetFilters} onRefresh={list.reload} loading={list.loading}
          activeCount={Object.values(filters).filter(Boolean).length}>
          <SearchInput value={filters.q} onChange={(q) => setFilters({ q })} placeholder="搜索名称" />
          <Select value={filters.is_enabled ?? 'all'} onValueChange={(v) => setFilters({ is_enabled: v === 'all' ? undefined : v })}>
            <SelectTrigger size="sm" className="h-8 w-[100px] text-[13px]" aria-label="状态">
              <SelectValue placeholder="状态" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">全部状态</SelectItem>
              {ENABLED_OPTIONS.map((o) => <SelectItem key={o.value} value={o.value}>{o.label}</SelectItem>)}
            </SelectContent>
          </Select>
          {isAdmin && (
            <Select value={filters.user_id ?? 'all'} onValueChange={(v) => setFilters({ user_id: v === 'all' ? undefined : v })}>
              <SelectTrigger size="sm" className="h-8 w-[150px] text-[13px]" aria-label="归属">
                <SelectValue placeholder="归属" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="all">全部归属</SelectItem>
                {(owners.data?.items ?? []).map((u) => <SelectItem key={u.id} value={String(u.id)}>{u.username}</SelectItem>)}
              </SelectContent>
            </Select>
          )}
        </FilterBar>
      }
      batch={
        <BatchActionBar
          count={list.selectedKeys.length}
          onClear={list.clearSelection}
          running={batch.running}
          actions={[
            { key: 'enable', label: '批量启用', run: () => batch.run(() => batchApiKeys(list.selectedKeys, 'enable'), '已启用') },
            { key: 'disable', label: '批量禁用', confirm: `禁用选中的 ${list.selectedKeys.length} 个 Key？调用会立即被拒绝`, run: () => batch.run(() => batchApiKeys(list.selectedKeys, 'disable'), '已禁用') },
            { key: 'delete', label: '批量删除', danger: true, confirm: `删除选中的 ${list.selectedKeys.length} 个 Key？不可恢复`, run: () => batch.run(() => batchApiKeys(list.selectedKeys, 'delete'), '已删除') },
          ]}
        />
      }
    >
      <DataTable
        columns={columns}
        rows={list.items}
        rowKey={(r) => r.id}
        loading={list.loading}
        error={list.error}
        empty={empty}
        onRetry={list.reload}
        page={list.page}
        pageSize={list.pageSize}
        total={list.total}
        onPageChange={list.load}
        sort={list.sort}
        onSortChange={list.setSort}
        selectable
        selectedKeys={list.selectedKeys}
        onSelectionChange={list.setSelectedKeys}
      />
      <ApiKeyForm
        open={formOpen}
        editing={editing}
        scopeOptions={scopeOptions}
        onClose={() => setFormOpen(false)}
        onSaved={() => { list.reload(); setCurrent(null) }}
        onCreated={(key) => setCreatedKey({ value: key, rotated: false })}
        ownerOptions={isAdmin ? (owners.data?.items ?? []).map((u) => ({ value: u.id, label: u.username })) : undefined}
      />
      <CreatedKeyModal value={createdKey?.value ?? null} rotated={createdKey?.rotated} onClose={() => setCreatedKey(null)} />
      <ApiKeyDrawer apiKey={current} onClose={() => setCurrent(null)} onEdit={onEdit} onRotate={onRotate} />
      <BatchResultModal result={batch.result} onClose={batch.closeResult} nameOf={(id) => list.items.find((k) => k.id === id)?.name} />
    </ListPage>
  )
}
