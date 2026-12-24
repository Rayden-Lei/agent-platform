import { useCallback, useMemo, useState } from 'react'
import { History } from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import { toast } from 'sonner'
import { batchRuns, exportRuns, getRunsSummary, listRuns, type RunRow } from '../api'
import { usePagedList } from '../hooks/usePagedList'
import { useAsyncData } from '../hooks/useAsyncData'
import { useBatchAction } from '../hooks/useBatchAction'
import { useQueryState } from '../hooks/useQueryState'
import ListPage from '../components/layout/ListPage'
import PageHeader from '../components/layout/PageHeader'
import BatchActionBar from '../components/common/BatchActionBar'
import BatchResultModal from '../components/common/BatchResultModal'
import EmptyState from '../components/common/EmptyState'
import RunFilters, { type RunFilterValues } from '../components/runs/RunFilters'
import RunStatCards from '../components/runs/RunStatCards'
import { buildRunColumns } from '../components/runs/runColumns'
import ReviewDialog from '../components/runs/ReviewDialog'
import { useReview } from '../components/runs/useReview'
import DataTable from '../components/table/DataTable'
import { errorText } from '../utils/errors'

const DEFAULTS: RunFilterValues = { run_type: undefined, status: undefined, stuck: undefined, source: undefined, agent_id: undefined, workflow_id: undefined, model_id: undefined, api_key_id: undefined, q: undefined, started_from: undefined, started_to: undefined }

// 运行记录页：筛选（同步到 URL）→ 指标与状态切换随筛选联动 → 服务端排序的表格 → 行点击进详情页；待审核的行内直接通过 / 拒绝。
export default function Runs() {
  const navigate = useNavigate()
  const [filters, setFilters, resetFilters] = useQueryState(DEFAULTS)
  // q 依赖 ≤90 天的时间区间：URL 里带着 q 却没有区间（旧链接）时先去掉 q，避免列表与统计各报一次 400
  const effectiveFilters = useMemo(() => {
    const hasRange = Boolean(filters.started_from && filters.started_to)
    return filters.q && !hasRange ? { ...filters, q: undefined } : filters
  }, [filters])
  const list = usePagedList<RunRow>(listRuns, { filters: effectiveFilters, defaultSort: { field: 'id', order: 'desc' }, selectable: true, syncUrl: true })
  // 统计不随 status / stuck 变化：状态切换本身就是按状态切分的
  const summaryFilters = useMemo(() => ({ ...effectiveFilters, status: undefined, stuck: undefined }), [effectiveFilters])
  const summary = useAsyncData(() => getRunsSummary(summaryFilters), [JSON.stringify(summaryFilters)], { errorText: '加载统计失败' })
  const { reload: reloadList } = list
  const { reload: reloadSummary } = summary
  const refresh = useCallback(() => { reloadList(); reloadSummary(true) }, [reloadList, reloadSummary])
  const { reviewing, review, dialog } = useReview(refresh)
  const batch = useBatchAction(() => { list.clearSelection(); refresh() })
  const columns = useMemo(() => buildRunColumns({ onReview: review, reviewing, onChanged: refresh }), [review, reviewing, refresh])
  const [exporting, setExporting] = useState(false)
  const selected = list.selectedKeys

  // 服务端导出：按当前筛选导出完整 CSV（不是当前页）；失败时后端返回 {detail}，用页面的 toast 口径显示
  const exportAll = async () => {
    setExporting(true)
    try {
      await exportRuns({ ...effectiveFilters, sort: list.sort.field, order: list.sort.field ? list.sort.order : undefined })
    } catch (e) {
      toast.error(errorText(e, '导出失败'))
    } finally {
      setExporting(false)
    }
  }

  return (
    <ListPage
      header={<PageHeader icon={<History />} title="运行记录" description="对话与工作流的每次运行留痕；统计随筛选联动，成本为各运行收尾时的快照合计。" />}
      stats={<RunStatCards summary={summary.data} loading={summary.loading && !summary.data} activeStatus={filters.stuck ? 'stuck' : filters.status} onPickStatus={(v) => setFilters(v === 'stuck' ? { status: undefined, stuck: 'true' } : { status: v, stuck: undefined })} />}
      filters={<RunFilters values={filters} onChange={setFilters} onReset={resetFilters} onRefresh={refresh} onExport={exportAll} loading={list.loading} exporting={exporting} />}
      batch={<BatchActionBar count={selected.length} onClear={list.clearSelection} running={batch.running} actions={[
        { key: 'cancel', label: '取消运行', danger: true, confirm: `取消选中的 ${selected.length} 条运行？只对运行中的生效；正在进行的模型或接口调用不会被打断。`, run: () => batch.run(() => batchRuns(selected, 'cancel'), '已取消') },
        { key: 'mark_failed', label: '标记失败', danger: true, confirm: `把选中的 ${selected.length} 条运行标记为失败？只对卡住的生效；这里只改记录，不会中断仍在执行的外部调用。`, run: () => batch.run(() => batchRuns(selected, 'mark_failed'), '已标记失败') },
      ]} />}
    >
      <DataTable
        columns={columns}
        rows={list.items}
        rowKey={(r) => r.id}
        loading={list.loading}
        error={list.error}
        empty={<EmptyState description="当前筛选下没有运行记录。运行记录由对话、工作流运行与定时任务自动产生。" />}
        onRetry={list.reload}
        page={list.page}
        pageSize={list.pageSize}
        total={list.total}
        onPageChange={list.load}
        sort={list.sort}
        onSortChange={list.setSort}
        selectable
        selectedKeys={selected}
        onSelectionChange={list.setSelectedKeys}
        onRowClick={(r) => navigate(`/runs/${r.id}`)}
      />
      <ReviewDialog {...dialog} />
      <BatchResultModal result={batch.result} onClose={batch.closeResult} nameOf={(id) => `运行 #${id}`} />
    </ListPage>
  )
}
