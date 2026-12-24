import { ChevronLeft, ChevronRight } from 'lucide-react'

const PAGE_SIZE_OPTIONS = [10, 20, 50, 100]

interface Props {
  page: number
  pageSize: number
  total: number
  selectedCount: number
  onPageChange: (page: number, pageSize: number) => void
}

// 页码：首页、末页、当前页前后各一页，中间用省略号；七页以内全部列出
function pageList(page: number, last: number): (number | 'gap')[] {
  if (last <= 7) return Array.from({ length: last }, (_, i) => i + 1)
  const around = [page - 1, page, page + 1].filter((p) => p > 1 && p < last)
  const out: (number | 'gap')[] = [1]
  if (around[0] > 2) out.push('gap')
  out.push(...around)
  if (around[around.length - 1] < last - 1) out.push('gap')
  out.push(last)
  return out
}

// 分页：总数在左，翻页在右。一页就能放完时只显示总数，不摆一排点不动的按钮。
export default function TablePagination({ page, pageSize, total, selectedCount, onPageChange }: Props) {
  const last = Math.max(1, Math.ceil(total / pageSize))
  const singlePage = last === 1 && total <= PAGE_SIZE_OPTIONS[0]
  return (
    <div className="flex min-h-7 shrink-0 flex-wrap items-center justify-between gap-x-3 gap-y-2 pt-2.5">
      <span className="pl-1 text-[12.5px] tabular-nums text-muted-foreground">
        共 {total.toLocaleString()} 条{selectedCount > 0 ? `，已选 ${selectedCount} 条` : ''}
      </span>
      {!singlePage && (
        <nav aria-label="分页" className="flex flex-wrap items-center justify-end gap-0.5">
          <button type="button" className="data-page-btn" aria-label="上一页" disabled={page <= 1} onClick={() => onPageChange(page - 1, pageSize)}>
            <ChevronLeft className="size-4" />
          </button>
          {pageList(page, last).map((p, i) => (p === 'gap'
            ? <span key={`gap-${i}`} className="px-1 text-[12.5px] text-muted-foreground">…</span>
            : (
              <button key={p} type="button" className="data-page-btn" aria-label={`第 ${p} 页`} aria-current={p === page ? 'page' : undefined} onClick={() => onPageChange(p, pageSize)}>
                {p}
              </button>
            )))}
          <button type="button" className="data-page-btn" aria-label="下一页" disabled={page >= last} onClick={() => onPageChange(page + 1, pageSize)}>
            <ChevronRight className="size-4" />
          </button>
          <select value={pageSize} onChange={(e) => onPageChange(1, Number(e.target.value))} className="data-page-size ml-1.5" aria-label="每页条数">
            {PAGE_SIZE_OPTIONS.map((s) => <option key={s} value={s}>{s} 条/页</option>)}
          </select>
        </nav>
      )}
    </div>
  )
}
