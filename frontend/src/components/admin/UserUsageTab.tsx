import type { UserUsage30d } from '../../api'
import StatCards from '../layout/StatCards'
import { formatCost, formatNumber, formatPercent } from '../../utils/format'

// 用户详情「近 30 天用量」页签：运行数、成功率、token、成本（docs/15 OP-13）。
// 口径与服务端一致：成本读运行收尾时落库的快照，成功率的分母是成功 + 失败（没有样本时显示"-"）。
interface Props {
  usage: UserUsage30d | null
  loading?: boolean
}

export default function UserUsageTab({ usage, loading }: Props) {
  const u = usage
  return (
    <div className="flex flex-col gap-3">
      <StatCards
        cols={3}
        loading={loading && !u}
        items={[
          { key: 'total', title: '运行数', value: formatNumber(u?.total ?? 0), hint: u ? `成功 ${u.success} · 失败 ${u.failed}` : undefined },
          { key: 'rate', title: '成功率', value: formatPercent(u?.success_rate ?? null) },
          { key: 'tokens', title: 'Token', value: formatNumber(u?.total_tokens ?? 0), hint: u ? `输入 ${formatNumber(u.prompt_tokens)} · 输出 ${formatNumber(u.completion_tokens)}` : undefined },
          { key: 'cost', title: '成本', value: formatCost(u?.total_cost ?? 0), hint: '按运行收尾时的单价快照合计' },
        ]}
      />
      <p className="m-0 text-[12px] text-muted-foreground">
        近 30 天（按运行发起时间，左闭右开）。含对话、界面、API Key、定时任务与分享访客发起的运行。
      </p>
    </div>
  )
}
