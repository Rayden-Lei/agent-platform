import { useMemo, useState } from 'react'
import { toast } from 'sonner'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/shadcn/select'
import { Plus, Zap } from 'lucide-react'
import { batchModels, deleteModel, getModel, getModelDefaults, getModelUsage, listModels, testModel, toggleModel, type ModelRow } from '../api'
import { useAuth } from '../store/auth'
import { usePagedList } from '../hooks/usePagedList'
import { useQueryState } from '../hooks/useQueryState'
import { useBatchAction } from '../hooks/useBatchAction'
import { useOpenParam } from '../hooks/useOpenParam'
import { useAsyncData } from '../hooks/useAsyncData'
import { useSystemStatus } from '../hooks/useSystemStatus'
import { statusOptions } from '../constants/status'
import ListPage from '../components/layout/ListPage'
import PageHeader from '../components/layout/PageHeader'
import FilterBar from '../components/layout/FilterBar'
import SearchInput from '../components/common/SearchInput'
import EmptyState from '../components/common/EmptyState'
import BatchActionBar from '../components/common/BatchActionBar'
import BatchResultModal from '../components/common/BatchResultModal'
import ModelForm from '../components/models/ModelForm'
import ModelDrawer from '../components/models/ModelDrawer'
import SystemDefaults from '../components/models/SystemDefaults'
import { buildModelColumns } from '../components/models/modelColumns'
import DataTable from '../components/table/DataTable'
import Button from '../components/ui/Button'
import { errorText } from '../utils/errors'

type Filters = { q?: string; provider?: string; is_enabled?: string }
const DEFAULTS: Filters = { q: undefined, provider: undefined, is_enabled: undefined }
const ENABLED_OPTIONS = [{ value: 'true', label: '启用' }, { value: 'false', label: '停用' }]

// 模型管理：筛选 / 排序 / 启停开关 / 批量启停删除 / 连通测试 / 详情抽屉（?open= 深链）；熔断状态来自共享的系统状态轮询（30 秒）。
export default function Models() {
  const role = useAuth((s) => s.user?.role)
  const canManage = role === 'admin'
  const [filters, setFilters, resetFilters] = useQueryState(DEFAULTS)
  const [formOpen, setFormOpen] = useState(false)
  const [editing, setEditing] = useState<ModelRow | null>(null)
  const [current, setCurrent] = useState<ModelRow | null>(null)
  const [testingId, setTestingId] = useState<number | null>(null)
  const { status, refresh } = useSystemStatus(30000)
  const breakers = useMemo(() => Object.fromEntries((status?.model_breakers ?? []).map((b) => [b.model_id, b])), [status])
  const usage = useAsyncData(async () => Object.fromEntries((await getModelUsage({ days: 7 })).items.map((u) => [u.model_id, u])), [])
  const defaults = useAsyncData(getModelDefaults, [], { errorText: '加载默认模型失败' })
  const list = usePagedList<ModelRow>(listModels, { filters, selectable: canManage, syncUrl: true, emptyText: <EmptyState description="还没有接入模型。新增一个 OpenAI 兼容端点后，智能体才能对话。" action={canManage ? { label: '新增模型', onClick: () => { setEditing(null); setFormOpen(true) } } : undefined} /> })
  const batch = useBatchAction(() => { list.clearSelection(); list.reload() })
  // ?open= 深链：列表可能还没加载完或该模型不在当前筛选内，直接取详情打开
  useOpenParam((id) => { const row = list.items.find((m) => m.id === id); if (row) setCurrent(row); else getModel(id).then(setCurrent).catch((e) => toast.error(errorText(e, '模型不存在或无权查看'))) })

  // 连通测试：结果直接提示；成功会关闭该模型的熔断，测完刷新一次系统状态
  const onTest = async (record: ModelRow) => {
    setTestingId(record.id)
    try {
      const res = await testModel(record.id)
      const time = `耗时 ${res.data.latency_ms} ms${res.data.ttft_ms === null ? '' : `，首 token ${res.data.ttft_ms} ms`}`
      if (res.data.ok) toast.success(`连通正常：${res.data.reply || ''}（${time}）`)
      else toast.error(`连通失败：${res.data.error || '未知错误'}（${time}）`)
    } catch (e) { toast.error(errorText(e, '测试失败')) } finally { setTestingId(null); refresh() }
  }
  const onToggle = async (m: ModelRow) => { await toggleModel(m.id); list.reload() }
  const onDelete = async (m: ModelRow) => { try { await deleteModel(m.id); list.reload() } catch (e) { toast.error(errorText(e, '删除失败')) } }
  const onEdit = (m: ModelRow) => { setEditing(m); setFormOpen(true) }
  const columns = useMemo(() => buildModelColumns({ sort: list.sort, breakers, usage: usage.data ?? {}, defaults: defaults.data, testingId, canManage, onOpen: setCurrent, onToggle, onTest, onEdit, onDelete }), [list.sort, breakers, usage.data, defaults.data, testingId, canManage]) // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <ListPage
      header={<PageHeader icon={<Zap />} title="模型管理" description="LLM 接入配置；价格用于成本统计，连续失败会触发熔断，连通测试成功即恢复。" extra={canManage && <Button variant="primary" size="md" icon={<Plus />} onClick={() => { setEditing(null); setFormOpen(true) }}>新增模型</Button>} />}
      stats={<SystemDefaults defaults={defaults.data} loading={defaults.loading} error={defaults.error} canManage={canManage} onSaved={() => defaults.reload(true)} />}
      filters={
        <FilterBar onReset={resetFilters} onRefresh={() => { list.reload(); usage.reload(true); refresh() }} loading={list.loading}
        activeCount={Object.values(filters).filter(Boolean).length}>
          <SearchInput value={filters.q} onChange={(q) => setFilters({ q })} placeholder="搜索名称 / 模型名" />
          <Select value={filters.provider ?? 'all'} onValueChange={(v) => setFilters({ provider: v === 'all' ? undefined : v })}>
            <SelectTrigger size="sm" className="h-8 w-[130px] text-[13px]" aria-label="提供商"><SelectValue placeholder="提供商" /></SelectTrigger>
            <SelectContent>
              <SelectItem value="all">全部提供商</SelectItem>
              {statusOptions('provider').map((o) => <SelectItem key={o.value} value={o.value}>{o.label}</SelectItem>)}
            </SelectContent>
          </Select>
          <Select value={filters.is_enabled ?? 'all'} onValueChange={(v) => setFilters({ is_enabled: v === 'all' ? undefined : v })}>
            <SelectTrigger size="sm" className="h-8 w-[100px] text-[13px]" aria-label="状态"><SelectValue placeholder="状态" /></SelectTrigger>
            <SelectContent>
              <SelectItem value="all">全部状态</SelectItem>
              {ENABLED_OPTIONS.map((o) => <SelectItem key={o.value} value={o.value}>{o.label}</SelectItem>)}
            </SelectContent>
          </Select>
        </FilterBar>
      }
      batch={<BatchActionBar count={list.selectedKeys.length} onClear={list.clearSelection} running={batch.running} actions={[
        { key: 'enable', label: '批量启用', run: () => batch.run(() => batchModels(list.selectedKeys, 'enable'), '已启用') },
        { key: 'disable', label: '批量停用', confirm: `停用选中的 ${list.selectedKeys.length} 个模型？绑定它们的智能体将无法对话`, run: () => batch.run(() => batchModels(list.selectedKeys, 'disable'), '已停用') },
        { key: 'delete', label: '批量删除', danger: true, confirm: `删除选中的 ${list.selectedKeys.length} 个模型？`, run: () => batch.run(() => batchModels(list.selectedKeys, 'delete'), '已删除') },
      ]} />}
    >
      <DataTable
        columns={columns}
        rows={list.items}
        rowKey={(r) => r.id}
        loading={list.loading}
        error={list.error}
        empty={<EmptyState description="还没有接入模型。新增一个 OpenAI 兼容端点后，智能体才能对话。" action={canManage ? { label: '新增模型', onClick: () => { setEditing(null); setFormOpen(true) } } : undefined} />}
        onRetry={list.reload}
        page={list.page}
        pageSize={list.pageSize}
        total={list.total}
        onPageChange={list.load}
        sort={list.sort}
        onSortChange={list.setSort}
        selectable={canManage}
        selectedKeys={list.selectedKeys}
        onSelectionChange={list.setSelectedKeys}
      />
      <ModelForm open={formOpen} editing={editing} onClose={() => setFormOpen(false)} onSaved={() => { list.reload(); setCurrent(null); defaults.reload(true) }} />
      <ModelDrawer model={current} breaker={current ? breakers[current.id] : undefined} testing={testingId === current?.id} canManage={canManage} onClose={() => setCurrent(null)} onTest={onTest} onEdit={onEdit} />
      <BatchResultModal result={batch.result} onClose={batch.closeResult} nameOf={(id) => list.items.find((m) => m.id === id)?.name} />
    </ListPage>
  )
}
