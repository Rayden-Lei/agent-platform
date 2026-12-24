import type { ReactNode } from 'react'

// 列表页骨架：把 docs/07 第 1 节的 flex 链固化 —— 根 flex:1 minHeight:0，页头 / 筛选 / 统计 / 提示 / 批量条钉死，
// 只有 fixed-table-wrapper 里的表体滚动。页面代码只剩取数 hook、列定义与弹窗编排。
interface Props {
  header: ReactNode
  filters?: ReactNode
  stats?: ReactNode
  alert?: ReactNode
  batch?: ReactNode
  children: ReactNode
}

// empty:hidden：批量条、提示条没内容时自己返回 null，包着它的这层不能还占一份间距
const FIXED = 'shrink-0 empty:hidden'

export default function ListPage({ header, filters, stats, alert, batch, children }: Props) {
  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3">
      <div className={FIXED}>{header}</div>
      <div className={FIXED}>{alert}</div>
      <div className={FIXED}>{stats}</div>
      <div className={FIXED}>{filters}</div>
      <div className={FIXED}>{batch}</div>
      <div className="fixed-table-wrapper">{children}</div>
    </div>
  )
}
