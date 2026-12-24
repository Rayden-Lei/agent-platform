import type { ReactNode } from 'react'
import { cn } from 'cn'

// 字段清单：标签在上、值在下的只读信息块。详情页概览与各资源抽屉共用，
// 此前十来个文件各写一份 Field / Cell，标签宽度、字号、分隔方式各不相同。
interface ListProps {
  /** 宽屏列数；窄屏最多两列（短值并排、长值用 wide 占满一行），否则十来个字段要滚两屏 */
  cols?: 1 | 2 | 3
  /** 不要外框：已经放在面板里时用 */
  bare?: boolean
  className?: string
  children: ReactNode
}

const COLS: Record<number, string> = { 1: 'grid-cols-1', 2: 'grid-cols-2', 3: 'grid-cols-2 sm:grid-cols-3' }

export function InfoList({ cols = 2, bare = false, className, children }: ListProps) {
  return (
    <dl className={cn('m-0 grid gap-x-4 gap-y-3.5 sm:gap-x-6', COLS[cols], !bare && 'rounded-xl border border-border bg-card px-4 py-3.5', className)}>
      {children}
    </dl>
  )
}

export function InfoItem({ label, wide, children }: { label: ReactNode; wide?: boolean; children: ReactNode }) {
  return (
    <div className={cn('min-w-0', wide && 'col-span-full')}>
      <dt className="text-[12px] leading-4 text-muted-foreground">{label}</dt>
      <dd className="m-0 mt-1 min-w-0 text-[13px] leading-5 break-words text-foreground">{children}</dd>
    </div>
  )
}
