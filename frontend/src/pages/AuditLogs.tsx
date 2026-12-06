import { useMemo, useState } from 'react'
import { ScrollText } from 'lucide-react'
import { toast } from 'sonner'
import { exportAuditLogs, listAuditLogs, type AuditLogRow } from '../api'
import { usePagedList } from '../hooks/usePagedList'
import { useQueryState } from '../hooks/useQueryState'
import ListPage from '../components/layout/ListPage'
import PageHeader from '../components/layout/PageHeader'
import EmptyState from '../components/common/EmptyState'
import AuditFilters, { type AuditFilterValues } from '../components/admin/AuditFilters'
import AuditDetail from '../components/admin/AuditDetail'
import { buildAuditColumns } from '../components/admin/auditColumns'
import DataTable from '../components/table/DataTable'
import { errorText } from '../utils/errors'

const DEFAULTS: AuditFilterValues = { username: undefined, user_id: undefined, action: undefined, resource: undefined, resource_id: undefined, ip: undefined, created_from: undefined, created_to: undefined }

// 审计日志（只读）：多条件筛选同步 URL、服务端排序、展开看完整 detail、按当前筛选服务端导出 CSV。
export default function AuditLogs() {
  const [filters, setFilters, resetFilters] = useQueryState(DEFAULTS)
  const list = usePagedList<AuditLogRow>(listAuditLogs, { filters, defaultSort: { field: 'id', order: 'desc' }, syncUrl: true })
  const columns = useMemo(() => buildAuditColumns(), [])
  const [exporting, setExporting] = useState(false)

  // 服务端导出：按当前筛选导出完整 CSV（不是当前页）；失败时后端返回 {detail}，用页面的 toast 口径显示
  const exportAll = async () => {
    setExporting(true)
    try {
      await exportAuditLogs({ ...filters, sort: list.sort.field, order: list.sort.field ? list.sort.order : undefined })
    } catch (e) {
      toast.error(errorText(e, '导出失败'))
    } finally {
      setExporting(false)
    }
  }

  return (
    <ListPage
      header={<PageHeader icon={<ScrollText />} title="审计日志" description="谁在什么时候对哪条数据做了什么；只读，不可删改。导出按当前筛选生成完整 CSV。" />}
      filters={<AuditFilters values={filters} onChange={setFilters} onReset={resetFilters} onRefresh={list.reload} onExport={exportAll} loading={list.loading} exporting={exporting} />}
    >
      <DataTable
        columns={columns}
        rows={list.items}
        rowKey={(r) => r.id}
        loading={list.loading}
        error={list.error}
        empty={<EmptyState description="没有匹配的审计记录；登录、增删改、发布 / 回滚、检索都会留痕" />}
        onRetry={list.reload}
        page={list.page}
        pageSize={list.pageSize}
        total={list.total}
        onPageChange={list.load}
        sort={list.sort}
        onSortChange={list.setSort}
        expand={{
          expandable: (r) => !!r.detail && Object.keys(r.detail).length > 0,
          render: (r) => <AuditDetail detail={r.detail} />,
        }}
      />
    </ListPage>
  )
}
