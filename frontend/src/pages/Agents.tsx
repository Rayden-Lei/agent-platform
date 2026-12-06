import { useMemo, useState } from 'react'
import { toast } from "sonner"
import { Plus, Bot } from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import { batchAgents, deleteAgent, duplicateAgent, getAgent, listAgents, listModels, OPTIONS_PAGE, publishAgent, type AgentDetail, type AgentRow } from '../api'
import { usePagedList } from '../hooks/usePagedList'
import { useQueryState } from '../hooks/useQueryState'
import { useBatchAction } from '../hooks/useBatchAction'
import { useAsyncData } from '../hooks/useAsyncData'
import ListPage from '../components/layout/ListPage'
import PageHeader from '../components/layout/PageHeader'
import EmptyState from '../components/common/EmptyState'
import BatchActionBar from '../components/common/BatchActionBar'
import BatchResultModal from '../components/common/BatchResultModal'
import AgentFilters, { type AgentFilterValues } from '../components/agents/AgentFilters'
import PublishModal from '../components/agents/PublishModal'
import { buildAgentColumns } from '../components/agents/agentColumns'
import DataTable from '../components/table/DataTable'
import Button from '../components/ui/Button'
import { errorText } from '../utils/errors'

const DEFAULTS: AgentFilterValues = { q: undefined, status: undefined, model_id: undefined, tool_id: undefined, kb_id: undefined, prompt_template_id: undefined }

// 智能体列表：筛选（URL 同步）+ 服务端排序 + 行选择批量发布 / 下线 / 删除；名称进详情页，新增与编辑进装配页，
// 行上的发布先取详情再开发布弹窗（差异与预检要用草稿、线上两份快照）。
export default function Agents() {
  const navigate = useNavigate()
  const [filters, setFilters, resetFilters] = useQueryState(DEFAULTS)
  // 模型下拉的选项：取不到不阻塞列表，但筛选条要说明（原来静默成空数组，看起来像"系统里没有模型"）
  const models = useAsyncData(async () => (await listModels(OPTIONS_PAGE)).items, [], { errorText: '加载模型列表失败' })
  const [publishing, setPublishing] = useState<AgentDetail | null>(null)
  const [duplicatingId, setDuplicatingId] = useState<number | null>(null)
  const list = usePagedList<AgentRow>(listAgents, {
    filters,
    selectable: true,
    emptyText: <EmptyState description="还没有智能体。先配置模型，再创建智能体并发布，之后才能对话。" action={{ label: '新增智能体', onClick: () => navigate('/agents/new') }} />,
  })
  const batch = useBatchAction(() => { list.clearSelection(); list.reload() })

  const act = async (fn: () => Promise<unknown>, fallback: string) => {
    try { await fn(); list.reload() } catch (e) { toast.error(errorText(e, fallback)) }
  }
  const openPublish = (a: AgentRow) => getAgent(a.id).then(setPublishing).catch((e) => toast.error(errorText(e, '加载智能体失败')))
  // 复制：成功后跳副本的装配页（副本是草稿态，改完再发布）
  const duplicate = async (a: AgentRow) => {
    if (duplicatingId !== null) return
    setDuplicatingId(a.id)
    try {
      const copy = await duplicateAgent(a.id)
      toast.success(`已复制为「${copy.name}」`)
      navigate(`/agents/${copy.id}/edit`)
    } catch (e) { toast.error(errorText(e, '复制失败')) }
    finally { setDuplicatingId(null) }
  }
  const onPublish = async (note?: string) => {
    if (!publishing) return
    try {
      const r = await publishAgent(publishing.id, note)
      toast.success(r.publish_result === 'unchanged' ? '草稿与线上一致，无需发布' : `已发布，线上为 v${r.published_version}`)
      setPublishing(null)
      list.reload()
    } catch (e) { toast.error(errorText(e, '发布失败')); throw e }
  }
  const columns = useMemo(() => buildAgentColumns({
    sort: list.sort,
    onChat: (a) => navigate(`/chat?target=${a.id}`),
    onPublish: openPublish,
    onEdit: (a) => navigate(`/agents/${a.id}/edit`),
    onDuplicate: duplicate,
    onDelete: (a) => act(() => deleteAgent(a.id), '删除失败'),
    duplicatingId,
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }), [list.sort, duplicatingId])
  const nameOf = (id: number) => list.items.find((a) => a.id === id)?.name

  return (
    <ListPage
      header={<PageHeader icon={<Bot />} title="智能体管理" description="提示词、模型、工具与知识库的组合。保存只改草稿，发布后才对外生效；每次发布生成一个可回滚的版本。" extra={<Button variant="primary" size="md" icon={<Plus />} onClick={() => navigate('/agents/new')}>新增智能体</Button>} />}
      filters={<AgentFilters values={filters} onChange={setFilters} onReset={resetFilters} onRefresh={list.reload} models={models.data ?? []} modelsError={models.error} loading={list.loading} />}
      batch={
        <BatchActionBar
          count={list.selectedKeys.length}
          onClear={list.clearSelection}
          running={batch.running}
          actions={[
            { key: 'publish', label: '批量发布', confirm: `发布选中的 ${list.selectedKeys.length} 个智能体？草稿有改动的生成新版本并上线，与线上一致的不变`, run: () => batch.run(() => batchAgents(list.selectedKeys, 'publish'), '已发布') },
            { key: 'offline', label: '批量下线', confirm: `下线选中的 ${list.selectedKeys.length} 个智能体？对话、API Key 与工作流都不能再调用，重新发布即恢复`, run: () => batch.run(() => batchAgents(list.selectedKeys, 'offline'), '已下线') },
            { key: 'delete', label: '批量删除', danger: true, confirm: `删除选中的 ${list.selectedKeys.length} 个智能体？会话与运行记录会一并删除`, run: () => batch.run(() => batchAgents(list.selectedKeys, 'delete'), '已删除') },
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
        empty={<EmptyState description="还没有智能体。先配置模型，再创建智能体并发布，之后才能对话。" action={{ label: '新增智能体', onClick: () => navigate('/agents/new') }} />}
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
      <PublishModal agent={publishing} onClose={() => setPublishing(null)} onPublish={onPublish} />
      <BatchResultModal result={batch.result} onClose={batch.closeResult} nameOf={nameOf} />
    </ListPage>
  )
}
