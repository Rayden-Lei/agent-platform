import type { UserDeleteBlocker } from '../../api'
import EmptyState from '../common/EmptyState'

// 用户详情「名下资源」页签：清单 + 数量（docs/15 OP-13）。
// 服务端只列 count>0 的项，一项都没有时显示"暂无"。
// 运行记录不跳运行记录页：运行记录页的筛选条没有 user_id，链接过去不会生效（docs/07 第 7 节：
// 只放在 URL 里不生效的链接等于骗人）。
interface Props {
  resources: UserDeleteBlocker[]
}

export default function UserResourcesTab({ resources }: Props) {
  if (resources.length === 0) {
    return <EmptyState description="暂无：该用户名下没有配置资源，也没有使用记录。" />
  }
  return (
    <div className="flex flex-col gap-2">
      <ul className="m-0 flex flex-col gap-1 rounded-lg border border-border bg-card px-3 py-2.5 text-[13px]">
        {resources.map((r) => (
          <li key={r.kind} className="flex items-center justify-between gap-3">
            <span>{r.label}</span>
            <span className="tabular-nums text-muted-foreground">{r.count}</span>
          </li>
        ))}
      </ul>
      <p className="m-0 text-[12px] text-muted-foreground">
        只列有记录的项目。任意一项存在时都不能删除（删掉会连带删掉这些记录），只能停用。
      </p>
    </div>
  )
}
