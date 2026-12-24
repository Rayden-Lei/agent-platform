import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'
import TimeCell from '../common/TimeCell'

// 列表里反复出现的几种单元格。各页的列定义都从这里取，同一种信息在每张表里长得一样。

export const Dash = () => <span style={{ color: 'var(--fg-subtle)' }}>-</span>

// 两行单元格：上面是值，下面一行小字补充（最近运行时间、创建人……）
export function StackCell({ children, sub }: { children: ReactNode; sub?: ReactNode }) {
  return (
    <div className="min-w-0 leading-[18px]">
      <div className="truncate">{children}</div>
      {sub !== undefined && <div className="truncate text-[12px] text-muted-foreground">{sub}</div>}
    </div>
  )
}

// 名称列：名字进详情（to）或打开抽屉（onOpen）；description 传了就占第二行，没填的显示"没有描述"。
// 描述不再单独成列：它长短不一，独占一列时要么把别的列挤没、要么自己被挤成一条
interface NameCellProps {
  name: string
  to?: string
  onOpen?: () => void
  description?: string | null
  /** 名字后面的徽章（未发布修改、默认模型……） */
  after?: ReactNode
}
export function NameCell({ name, to, onOpen, description, after }: NameCellProps) {
  const className = "relative min-w-0 truncate text-left font-medium text-foreground after:absolute after:-inset-y-1.5 after:inset-x-0 after:content-[''] hover:text-primary"
  return (
    <div className="min-w-0 leading-[18px]">
      <div className="flex min-w-0 items-center gap-1.5">
        {to
          ? <Link to={to} title={name} className={className} onClick={(e) => e.stopPropagation()}>{name}</Link>
          : <button type="button" title={name} className={className} onClick={(e) => { e.stopPropagation(); onOpen?.() }}>{name}</button>}
        {after}
      </div>
      {description !== undefined && (
        <div className="mt-0.5 truncate text-[12px] font-normal text-muted-foreground" title={description || undefined}>{description || '没有描述'}</div>
      )}
    </div>
  )
}

// 更新列：多久以前改的，悬停看具体时间；第二行是谁建的
export function UpdatedCell({ at, by }: { at?: string | null; by?: string | null }) {
  return <StackCell sub={by === undefined ? undefined : by || '未知'}><TimeCell value={at} mode="relative" /></StackCell>
}

// 数量列：大于 0 时可点到按它筛选的列表
export function CountCell({ count, to, title }: { count?: number | null; to?: string; title?: string }) {
  if (!count) return <span className="tabular-nums" style={{ color: 'var(--fg-subtle)' }} title={title}>0</span>
  if (!to) return <span className="tabular-nums" title={title}>{count.toLocaleString()}</span>
  return <Link to={to} title={title} onClick={(e) => e.stopPropagation()} className="tabular-nums text-primary hover:underline">{count.toLocaleString()}</Link>
}

// 标识符、地址这类要逐字符辨认的内容用等宽字
export function CodeCell({ value, title }: { value?: string | null; title?: string }) {
  if (!value) return <Dash />
  return <span className="block truncate font-mono text-[12px] text-muted-foreground" title={title ?? value}>{value}</span>
}
