import { useMemo, useState } from 'react'
import { History } from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import { toast } from 'sonner'
import { exportRuns, getRunsSummary, listRuns, type RunRow } from '../api'
import { usePagedList } from '../hooks/usePagedList'
import { useAsyncData } from '../hooks/useAsyncData'
import { useQueryState } from '../hooks/useQueryState'
import ListPage from '../components/layout/ListPage'
import PageHeader from '../components/layout/PageHeader'
import EmptyState from '../components/common/EmptyState'
import RunFilters, { type RunFilterValues } from '../components/runs/RunFilters'
import RunStatCards from '../components/runs/RunStatCards'
import { buildRunColumns } from '../components/runs/runColumns'
import ReviewDialog from '../components/runs/ReviewDialog'
import { useReview } from '../components/runs/useReview'
import DataTable from '../components/table/DataTable'
import { errorText } from '../utils/errors'

const DEFAULTS: RunFilterValues = { run_type: undefined, status: undefined, source: undefined, agent_id: undefined, workflow_id: undefined, model_id: undefined, api_key_id: undefined, q: undefined, started_from: undefined, started_to: undefined }

// 运行记录页：筛选（同步到 URL）→ 统计卡随筛选联动（点卡即筛状态）→ 服务端排序的表格 → 行点击进详情页；待审核的行内直接通过 / 拒绝。
export default function Runs() {
  const navigate = useNavigate()
  const [filters, setFilters, resetFilters] = useQueryState(DEFAULTS)
  // q 依赖 ≤90 天的时间区间：URL 里带着 q 却没有区间（旧链接）时先去掉 q，避免列表与统计各报一次 400
  const effectiveFilters = useMemo(() => {
    const hasRange = Boolean(filters.started_from && filters.started_to)
    return filters.q && !hasRange ? { ...filters, q: undefined } : filters
  }, [filters])
  const list = usePagedList<RunRow>(listRuns, { filters: effectiveFilters, defaultSort: { field: 'id', order: 'desc' }, syncUrl: true })
  // 统计不随 status 变化：状态卡本身就是按状态切分的
  const summaryFilters = useMemo(() => ({ ...effectiveFilters, status: undefined }), [effectiveFilters])
  const summary = useAsyncData(() => getRunsSummary(summaryFilters), [JSON.stringify(summaryFilters)], { errorText: '加载统计失败' })
  const { reviewing, review, dialog } = useReview(() => { list.reload(); summary.reload(true) })
  const columns = useMemo(() => buildRunColumns({ onReview: review, reviewing }), [review, reviewing])
  const [exporting, setExporting] = useState(false)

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
      stats={<RunStatCards summary={summary.data} loading={summary.loading && !summary.data} activeStatus={filters.status} onPickStatus={(status) => setFilters({ status })} />}
      filters={<RunFilters values={filters} onChange={setFilters} onReset={resetFilters} onRefresh={() => { list.reload(); summary.reload(true) }} onExport={exportAll} loading={list.loading} exporting={exporting} />}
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
        onRowClick={(r) => navigate(`/runs/${r.id}`)}
      />
      <ReviewDialog {...dialog} />
    </ListPage>
  )
}
