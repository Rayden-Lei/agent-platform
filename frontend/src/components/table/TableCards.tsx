import type { DataColumn } from './DataTable'
import TableCheckbox from './TableCheckbox'

// 窄屏形态：每行一张卡片。标题行 + 「字段名 : 值」若干行 + 操作区。
interface Props<T> {
  columns: DataColumn<T>[]
  rows: T[]
  rowKey: (row: T) => string | number
  loading?: boolean
  selectable?: boolean
  selectedKeys: number[]
  onToggle: (id: number) => void
  onRowClick?: (row: T) => void
}

const CARD = 'shrink-0 overflow-hidden rounded-xl border border-border bg-card shadow-(--shadow-card)'

export default function TableCards<T>({ columns, rows, rowKey, loading, selectable, selectedKeys, onToggle, onRowClick }: Props<T>) {
  if (loading) {
    return Array.from({ length: 4 }, (_, i) => (
      <div key={i} className={`${CARD} p-3.5`} aria-hidden="true">
        <span className="mb-2.5 block h-3.5 w-[45%] rounded bg-secondary" />
        <span className="mb-2 block h-3 w-[70%] rounded bg-secondary" />
        <span className="block h-3 w-[55%] rounded bg-secondary" />
      </div>
    ))
  }
  const primary = columns.find((c) => c.primary) ?? columns[0]
  // 操作列（pinRight）单独占一行按钮区：混在「字段名 : 值」里会被塞进可截断的窄格，按钮互相挤成省略号
  const actions = columns.find((c) => c.pinRight)
  const rest = columns.filter((c) => c !== primary && c !== actions && !c.hideOnMobile)
  return rows.map((row) => {
    const id = Number(rowKey(row))
    return (
      // CARD 里的 shrink-0 不能省：容器是 flex 列 + 滚动，卡片默认可收缩，条目一多会被等比压扁成一条线（2026-11-06）
      <div key={String(rowKey(row))} className={CARD} onClick={() => onRowClick?.(row)}>
        <div className="flex items-start gap-2.5 px-3.5 pt-3 pb-1.5">
          {selectable && <span className="pt-0.5"><TableCheckbox checked={selectedKeys.includes(id)} onChange={() => onToggle(id)} label="选择本行" /></span>}
          <div className="min-w-0 flex-1 text-[14.5px] font-semibold text-foreground">{primary.cell(row)}</div>
        </div>
        <div className="px-3.5 pb-2.5">
          {rest.map((c) => (
            <div key={c.key} className="flex items-center justify-between gap-3 py-1">
              {!c.hideLabelOnMobile && <span className="shrink-0 text-[12px] text-muted-foreground">{c.header}</span>}
              <div className="min-w-0 truncate text-right text-[13px] text-foreground">{c.cell(row)}</div>
            </div>
          ))}
        </div>
        {actions && (
          <div className="data-card-actions flex flex-wrap items-center gap-1.5 border-t border-border px-3.5 py-2" onClick={(e) => e.stopPropagation()}>
            {actions.cell(row)}
          </div>
        )}
      </div>
    )
  })
}
