import ActionMenu, { isAction, useRunAction, type MaybeAction } from '../ui/ActionMenu'
import Button from '../ui/Button'

// 详情页头的操作：常用的两三个是按钮，复制、下线、删除这类收进「更多」。
// 原来六七个按钮排一排，主次不分，"删除"还紧挨着"复制"。
interface Props {
  actions: MaybeAction[]
  more?: MaybeAction[]
}

export default function HeaderActions({ actions, more = [] }: Props) {
  const run = useRunAction()
  return (
    <>
      {actions.filter(isAction).map((a) => (
        <Button key={a.key} size="md" variant={a.primary ? 'primary' : a.danger ? 'danger' : 'secondary'} icon={a.icon} disabled={a.disabled} title={a.title} onClick={() => void run(a)}>
          {a.label}
        </Button>
      ))}
      <ActionMenu actions={more} size="md" />
    </>
  )
}
