import { useState } from 'react'
import { getApiKeyUsage } from '../../api'
import { useAsyncData } from '../../hooks/useAsyncData'
import { formatCost, formatNumber, formatPercent } from '../../utils/format'
import Sparkline from '../charts/Sparkline'
import UsagePanel, { USAGE_WINDOWS, UsageMetric } from '../common/UsagePanel'

// API Key 详情抽屉里的"近期用量"（docs/15 PB-13）：时间窗汇总 + 每日调用次数走势。
// 此前只有累计 used 与最后使用时间，看不出最近有没有在用、失败多不多、花了多少。
export default function ApiKeyUsage({ keyId }: { keyId: number }) {
  const [days, setDays] = useState<number>(USAGE_WINDOWS[0])
  // 换窗口时保留旧数据只置 loading（同一个 Key 换统计口径，不是换对象）
  const usage = useAsyncData(() => getApiKeyUsage(keyId, days), [keyId, days], { errorText: '加载用量失败', resetOnDepsChange: false })
  const data = usage.data
  const summary = data?.summary

  return (
    <UsagePanel days={days} onDaysChange={setDays} error={usage.error} empty={summary?.total === 0 ? `近 ${data?.days} 天没有通过这个 Key 发起的运行` : null}>
      {data && summary && (
        <div className="flex flex-col gap-3">
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <UsageMetric label="调用次数" value={formatNumber(summary.total)} />
            <UsageMetric label="成功率" value={formatPercent(summary.success_rate)} />
            <UsageMetric label="Token" value={formatNumber(summary.total_tokens)} />
            <UsageMetric label="成本" value={formatCost(summary.cost)} />
          </div>
          <div>
            <div className="mb-1 text-[12px] text-muted-foreground">每日调用次数（{data.timezone}）</div>
            <Sparkline data={data.items.map((d) => d.total)} />
          </div>
        </div>
      )}
    </UsagePanel>
  )
}
