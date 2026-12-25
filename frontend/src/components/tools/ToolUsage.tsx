import { useState } from 'react'
import { getToolUsage } from '../../api'
import { useAsyncData } from '../../hooks/useAsyncData'
import { formatNumber, formatPercent } from '../../utils/format'
import { formatDuration } from '../../utils/time'
import UsagePanel, { USAGE_WINDOWS, UsageMetric } from '../common/UsagePanel'

// 这个工具最近好不好用（docs/15 RS-09）：次数、成功率、快慢。只算正式使用，测试与调试不计
export default function ToolUsage({ toolId }: { toolId: number }) {
  const [days, setDays] = useState<number>(USAGE_WINDOWS[0])
  const usage = useAsyncData(() => getToolUsage({ tool_id: toolId, days }), [toolId, days], { errorText: '加载用量失败', resetOnDepsChange: false })
  const row = usage.data?.items[0]
  const problems = row && [row.failed && `${row.failed} 次失败`, row.denied && `${row.denied} 次被拦截`].filter(Boolean).join('，')

  return (
    <UsagePanel days={days} onDaysChange={setDays} error={usage.error}
      empty={usage.data && !row ? `近 ${usage.data.days} 天没有正式调用（工具页测试与装配页调试不计入）` : null}>
      {row && (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <UsageMetric label="调用次数" value={formatNumber(row.calls)} />
          <UsageMetric label="成功率" value={formatPercent(row.success_rate)} hint={problems} />
          <UsageMetric label="平均耗时" value={formatDuration(row.avg_duration_ms)} />
          <UsageMetric label="P95 耗时" value={formatDuration(row.p95_duration_ms)} hint="95% 的调用不超过它" />
        </div>
      )}
    </UsagePanel>
  )
}
