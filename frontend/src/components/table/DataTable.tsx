import { Fragment, useEffect, useRef, useState, type ReactNode } from 'react'
import { ChevronDown, ChevronRight, ChevronUp, ChevronsUpDown } from 'lucide-react'
import { Skeleton } from '@/components/shadcn/skeleton'
import EmptyState from '../common/EmptyState'
import ErrorState from '../common/ErrorState'
import TableCards from './TableCards'
import TableCheckbox from './TableCheckbox'
import TablePagination from './TablePagination'

// 数据表格：同一份列定义渲染两种形态 —— 桌面是表格、窄屏是卡片（TableCards）。
// 服务端分页与排序（数据量大，前端不做全量排序）；行选择跨页保留。样式在 styles/data-table.css。

export interface DataColumn<T> {
  /** 列标识；sortable 时作为服务端排序字段 */
  key: string
  header: ReactNode
  /** 桌面端固定列宽（px）。不写 = 平分剩余空间，每张表至少留一列不写，否则宽屏上多出来的空间会摊给所有列 */
  width?: number
  /** 不写 width 的列最少留多宽，默认 200；表格总宽不够时横向滚动，不会把它压扁 */
  minWidth?: number
  align?: 'left' | 'center' | 'right'
  /** 表头可点，触发服务端排序 */
  sortable?: boolean
  /** 单元格内容。默认单行、放不下省略；要显示两行用 cells.tsx 里的 NameCell / StackCell */
  cell: (row: T) => ReactNode
  /** 窄屏卡片里不展示（次要列） */
  hideOnMobile?: boolean
  /** 窄屏卡片里作为标题行展示 */
  primary?: boolean
  /** 窄屏卡片里是否显示字段名，默认显示 */
  hideLabelOnMobile?: boolean
  /** 横向滚动时钉在右边（操作列），每张表最多一列 */
  pinRight?: boolean
}

export interface SortState {
  field?: string
  order?: 'asc' | 'desc'
}

export interface DataTableProps<T> {
  columns: DataColumn<T>[]
  rows: T[]
  rowKey: (row: T) => string | number
  loading?: boolean
  error?: string | null
  empty?: ReactNode
  onRetry?: () => void

  page?: number
  pageSize?: number
  total?: number
  onPageChange?: (page: number, pageSize: number) => void

  sort?: SortState
  onSortChange?: (sort: SortState) => void

  selectable?: boolean
  selectedKeys?: number[]
  onSelectionChange?: (keys: number[]) => void

  onRowClick?: (row: T) => void

  /** 行展开（审计日志看完整 JSON 这类）：返回 null 的行不可展开 */
  expand?: {
    render: (row: T) => ReactNode
    expandable?: (row: T) => boolean
  }
}

const SELECT_WIDTH = 42
const EXPAND_WIDTH = 38
const FLEX_MIN_WIDTH = 200

// 右边还有没有被操作列盖住的内容：有才给操作列加阴影，提示可以横向滚动
function useMoreRight() {
  const ref = useRef<HTMLDivElement>(null)
  const [moreRight, setMoreRight] = useState(false)
  useEffect(() => {
    const el = ref.current
    if (!el) return
    const measure = () => setMoreRight(el.scrollWidth - el.clientWidth - el.scrollLeft > 1)
    measure()
    el.addEventListener('scroll', measure, { passive: true })
    const observer = new ResizeObserver(measure)
    observer.observe(el)
    return () => { el.removeEventListener('scroll', measure); observer.disconnect() }
  })
  return { ref, moreRight }
}

function SortButton({ label, state, onClick }: { label: ReactNode; state?: 'asc' | 'desc'; onClick: () => void }) {
  const Icon = state === 'asc' ? ChevronUp : state === 'desc' ? ChevronDown : ChevronsUpDown
  return (
    <button type="button" className="data-table-sort" onClick={onClick}>
      <span className="truncate">{label}</span>
      <Icon className="size-3 shrink-0" style={{ color: state ? 'var(--accent)' : undefined, opacity: state ? 1 : 0.5 }} aria-hidden="true" />
    </button>
  )
}

export default function DataTable<T>({
  columns, rows, rowKey, loading, error, empty, onRetry,
  page = 1, pageSize = 20, total = 0, onPageChange,
  sort, onSortChange,
  selectable, selectedKeys = [], onSelectionChange,
  onRowClick, expand,
}: DataTableProps<T>) {
  const [expandedKeys, setExpandedKeys] = useState<string[]>([])
  const { ref: frameRef, moreRight } = useMoreRight()
  const toggleExpand = (key: string) => setExpandedKeys((keys) => (keys.includes(key) ? keys.filter((k) => k !== key) : [...keys, key]))

  const pageIds = rows.map((r) => Number(rowKey(r)))
  const allSelected = pageIds.length > 0 && pageIds.every((id) => selectedKeys.includes(id))
  const someSelected = pageIds.some((id) => selectedKeys.includes(id))
  const toggleAll = () => onSelectionChange?.(allSelected ? selectedKeys.filter((k) => !pageIds.includes(k)) : Array.from(new Set([...selectedKeys, ...pageIds])))
  const toggleOne = (id: number) => onSelectionChange?.(selectedKeys.includes(id) ? selectedKeys.filter((k) => k !== id) : [...selectedKeys, id])

  if (error) return <div className="data-table-frame"><ErrorState message={error} onRetry={onRetry} /></div>
  if (!loading && rows.length === 0) {
    return <div className="data-table-frame">{typeof empty === 'object' && empty !== null ? empty : <EmptyState description={empty ?? '暂无数据'} />}</div>
  }

  const minWidth = (selectable ? SELECT_WIDTH : 0) + (expand ? EXPAND_WIDTH : 0) + columns.reduce((sum, c) => sum + (c.width ?? c.minWidth ?? FLEX_MIN_WIDTH), 0)
  const columnCount = columns.length + (selectable ? 1 : 0) + (expand ? 1 : 0)
  const alignOf = (c: DataColumn<T>) => (c.align ? { textAlign: c.align } : undefined)

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      {/* 断点用 lg(1024) 而不是 md(768)：竖握的平板只有 768px，多数表格宽度过千，在 768～1023 之间用表格只能横向拽，卡片更好读 */}
      <div ref={frameRef} className="data-table-frame hidden lg:block" data-more-right={moreRight || undefined}>
        <table className="data-table" style={{ minWidth }}>
          <colgroup>
            {expand && <col style={{ width: EXPAND_WIDTH }} />}
            {selectable && <col style={{ width: SELECT_WIDTH }} />}
            {columns.map((c) => <col key={c.key} style={{ width: c.width }} />)}
          </colgroup>
          <thead>
            <tr>
              {expand && <th aria-label="展开" />}
              {selectable && <th><TableCheckbox checked={allSelected} indeterminate={someSelected} onChange={toggleAll} label="全选" /></th>}
              {columns.map((c) => {
                const state = sort?.field === c.key ? sort.order : undefined
                return (
                  <th key={c.key} className={c.pinRight ? 'is-pinned' : undefined} style={alignOf(c)}
                    aria-sort={state ? (state === 'asc' ? 'ascending' : 'descending') : undefined}>
                    {c.sortable && onSortChange
                      ? <SortButton label={c.header} state={state} onClick={() => onSortChange({ field: c.key, order: state === 'asc' ? 'desc' : 'asc' })} />
                      : c.header}
                  </th>
                )
              })}
            </tr>
          </thead>
          <tbody>
            {loading ? Array.from({ length: Math.min(pageSize, 8) }, (_, i) => (
              <tr key={`skeleton-${i}`}>
                {expand && <td />}
                {selectable && <td />}
                {columns.map((c) => <td key={c.key} className={c.pinRight ? 'is-pinned' : undefined}><Skeleton className="h-3 w-3/5" /></td>)}
              </tr>
            )) : rows.map((row) => {
              const key = String(rowKey(row))
              const id = Number(key)
              const canExpand = !!expand && (expand.expandable ? expand.expandable(row) : true)
              const expanded = canExpand && expandedKeys.includes(key)
              return (
                <Fragment key={key}>
                  <tr data-clickable={onRowClick ? '' : undefined} data-selected={selectable && selectedKeys.includes(id) ? '' : undefined} onClick={() => onRowClick?.(row)}>
                    {expand && (
                      <td>
                        {canExpand && (
                          <button
                            type="button"
                            aria-label={expanded ? '收起详情' : '展开详情'}
                            aria-expanded={expanded}
                            onClick={(e) => { e.stopPropagation(); toggleExpand(key) }}
                            className="relative flex size-5 items-center justify-center rounded text-muted-foreground after:absolute after:-inset-1.5 after:content-[''] hover:bg-accent"
                          >
                            <ChevronRight className="size-3.5 transition-transform" style={{ transform: expanded ? 'rotate(90deg)' : undefined }} aria-hidden="true" />
                          </button>
                        )}
                      </td>
                    )}
                    {selectable && <td><TableCheckbox checked={selectedKeys.includes(id)} onChange={() => toggleOne(id)} label="选择本行" /></td>}
                    {columns.map((c) => <td key={c.key} className={c.pinRight ? 'is-pinned' : undefined} style={alignOf(c)}>{c.cell(row)}</td>)}
                  </tr>
                  {expanded && <tr><td className="is-expand" colSpan={columnCount}>{expand?.render(row)}</td></tr>}
                </Fragment>
              )
            })}
          </tbody>
        </table>
      </div>

      <div className="flex min-h-0 flex-1 flex-col gap-2.5 overflow-auto lg:hidden">
        <TableCards columns={columns} rows={rows} rowKey={rowKey} loading={loading} selectable={selectable} selectedKeys={selectedKeys} onToggle={toggleOne} onRowClick={onRowClick} />
      </div>

      {onPageChange && total > 0 && (
        <TablePagination page={page} pageSize={pageSize} total={total} selectedCount={selectedKeys.length} onPageChange={onPageChange} />
      )}
    </div>
  )
}
