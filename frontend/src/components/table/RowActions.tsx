import ActionMenu, { isAction, useRunAction, type MaybeAction } from '../ui/ActionMenu'
import Button from '../ui/Button'

// 行操作：最常用的一两个直接露出来，其余收进「更多」，删除在菜单最下面单独隔开。
// 原来每行摆三到五个描边按钮，一屏上百个框，操作列比数据还宽，放不下时"删除"被裁掉一半。
interface Props {
  /** 直接露出的动作 */
  actions: MaybeAction[]
  /** 收进「更多」的动作 */
  more?: MaybeAction[]
}

export default function RowActions({ actions, more = [] }: Props) {
  const run = useRunAction()
  return (
    // 整行可点时，点操作不能同时触发行点击
    <span className="inline-flex items-center gap-1" onClick={(e) => e.stopPropagation()}>
      {actions.filter(isAction).map((a) => (
        <Button key={a.key} size="sm" variant={a.primary ? 'primary' : 'ghost'} icon={a.icon} disabled={a.disabled} title={a.title}
          className={a.primary ? undefined : 'px-2 text-foreground'} onClick={() => void run(a)}>
          {a.label}
        </Button>
      ))}
      <ActionMenu actions={more} />
    </span>
  )
}
