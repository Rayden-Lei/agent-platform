import type { UserRecentLogin } from '../../api'
import EmptyState from '../common/EmptyState'
import TimeCell from '../common/TimeCell'

// 用户详情「最近登录」页签（docs/15 OP-13）：近 90 天最近 20 次，含失败的尝试，新的在前。
// 服务端给的顺序就是新的在前，这里按原顺序展示，不再自己排一次。
interface Props {
  logins: UserRecentLogin[]
}

export default function UserLoginsTab({ logins }: Props) {
  if (logins.length === 0) {
    return <EmptyState description="近 90 天没有登录记录（失败的尝试也会算进来）。" />
  }
  return (
    <div className="flex flex-col gap-2">
      <ul className="m-0 flex flex-col gap-1 rounded-lg border border-border bg-card px-3 py-2.5 text-[13px]">
        {logins.map((l, i) => (
          <li key={`${l.created_at}-${i}`} className="flex items-center justify-between gap-3">
            <TimeCell value={l.created_at} />
            <span className="flex items-center gap-3">
              <span className="font-mono text-[12px] text-muted-foreground">{l.ip ?? '-'}</span>
              <span className={l.success ? 'text-[12.5px] text-muted-foreground' : 'text-[12.5px] text-destructive'}>
                {l.success ? '成功' : '失败'}
              </span>
            </span>
          </li>
        ))}
      </ul>
      <p className="m-0 text-[12px] text-muted-foreground">近 90 天最多 20 条，失败的口令尝试也算登录记录。</p>
    </div>
  )
}
