import type { ReactNode } from 'react'
import { Ellipsis } from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from '@/components/shadcn/dropdown-menu'
import Button from './Button'
import { confirmAction } from './confirm'

// 一个可执行的动作：表格行操作（RowActions）与详情页头的「更多」共用同一种描述，确认、跳转、禁用原因只写一遍。
export interface Action {
  key: string
  label: string
  icon?: ReactNode
  onSelect?: () => void
  /** 跳转类动作：给地址就不用写 onSelect */
  to?: string
  disabled?: boolean
  /** 不可用的原因、动作的补充说明 */
  title?: string
  /** 需要确认时的文案：第一个「？」之前是标题，之后是说明 */
  confirm?: string
  danger?: boolean
  /** 当下最该做的事（发布、继续处理），用主色按钮 */
  primary?: boolean
}
// 允许在数组里直接写条件：cond && {...}
export type MaybeAction = Action | null | undefined | false
export const isAction = (a: MaybeAction): a is Action => !!a

export function useRunAction() {
  const navigate = useNavigate()
  return async (a: Action) => {
    if (a.confirm && !(await confirmAction(a.confirm, { label: a.label, danger: a.danger }))) return
    if (a.to) navigate(a.to)
    else a.onSelect?.()
  }
}

// 「更多」菜单：不常用的动作收在这里；危险动作一律排最下面、用分隔线隔开。没有动作时不渲染
export default function ActionMenu({ actions, size = 'sm' }: { actions: MaybeAction[]; size?: 'sm' | 'md' }) {
  const run = useRunAction()
  const items = actions.filter(isAction)
  if (!items.length) return null
  const plain = items.filter((a) => !a.danger)
  const danger = items.filter((a) => a.danger)
  const item = (a: Action) => (
    <DropdownMenuItem key={a.key} disabled={a.disabled} title={a.title} variant={a.danger ? 'destructive' : 'default'} className="text-[13px] [&_svg]:size-3.5" onSelect={() => void run(a)}>
      {a.icon}{a.label}
    </DropdownMenuItem>
  )
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button size={size} variant={size === 'md' ? 'secondary' : 'ghost'} aria-label="更多操作" className={size === 'md' ? 'w-8 px-0' : 'w-7 px-0'}><Ellipsis className="size-4" /></Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="min-w-36">
        {plain.map(item)}
        {plain.length > 0 && danger.length > 0 && <DropdownMenuSeparator />}
        {danger.map(item)}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
