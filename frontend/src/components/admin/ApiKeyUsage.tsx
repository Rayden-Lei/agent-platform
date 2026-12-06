import { useState } from 'react'
import { getApiKeyUsage } from '../../api'
import { useAsyncData } from '../../hooks/useAsyncData'
import { formatCost, formatNumber, formatPercent } from '../../utils/format'
import Sparkline from '../charts/Sparkline'

// API Key 详情抽屉里的"近期用量"（docs/15 PB-13）：时间窗汇总 + 每日调用次数走势。
// 此前只有累计 used 与最后使用时间，看不出最近有没有在用、失败多不多、花了多少。
const WINDOWS = [7, 30] as const

function Metric({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <div className="text-[12px] text-muted-foreground">{label}</div>
      <div className="mt-0.5 text-[15px] font-semibold text-foreground">{value}</div>
    </div>
  )
}

export default function ApiKeyUsage({ keyId }: { keyId: number }) {
  const [days, setDays] = useState<number>(WINDOWS[0])
  // 换窗口时保留旧数据只置 loading（同一个 Key 换统计口径，不是换对象）
  const usage = useAsyncData(() => getApiKeyUsage(keyId, days), [keyId, days], { errorText: '加载用量失败', resetOnDepsChange: false })
  const data = usage.data
  const summary = data?.summary

  return (
    <section className="flex flex-col gap-2">
      <div className="flex items-center justify-between">
        <h3 className="m-0 text-[13px] font-semibold text-foreground">近期用量</h3>
        <span className="inline-flex gap-1">
          {WINDOWS.map((d) => (
            <button
              key={d}
              type="button"
              onClick={() => setDays(d)}
              className={`rounded-md px-2 py-0.5 text-[12px] ${d === days ? 'bg-secondary font-medium text-foreground' : 'text-muted-foreground hover:text-foreground'}`}
            >
              近 {d} 天
            </button>
          ))}
        </span>
      </div>
      <div className="rounded-lg border border-border bg-card p-3.5">
        {usage.error ? (
          <p className="m-0 text-[13px] text-destructive">{usage.error}</p>
        ) : !summary ? (
          <p className="m-0 text-[13px] text-muted-foreground">加载中…</p>
        ) : summary.total === 0 ? (
          <p className="m-0 text-[13px] text-muted-foreground">近 {data.days} 天没有通过这个 Key 发起的运行</p>
        ) : (
          <div className="flex flex-col gap-3">
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              <Metric label="调用次数" value={formatNumber(summary.total)} />
              <Metric label="成功率" value={formatPercent(summary.success_rate)} />
              <Metric label="Token" value={formatNumber(summary.total_tokens)} />
              <Metric label="成本" value={formatCost(summary.cost)} />
            </div>
            <div>
              <div className="mb-1 text-[12px] text-muted-foreground">每日调用次数（{data.timezone}）</div>
              <Sparkline data={data.items.map((d) => d.total)} />
            </div>
          </div>
        )}
      </div>
    </section>
  )
}
