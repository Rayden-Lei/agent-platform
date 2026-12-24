import { useState } from 'react'
import { BarChart3 } from 'lucide-react'
import type { RunsSummary } from '../../api'
import ChartCard from '../charts/ChartCard'
import StackedBar from '../charts/StackedBar'
import StatCards from '../layout/StatCards'
import Button from '../ui/Button'
import { formatCost, formatNumber, formatPercent } from '../../utils/format'
import { formatDuration } from '../../utils/time'

// 运行记录统计区：一条指标 + 一行状态切换（点一下即按状态过滤，数字就是各状态的条数）。
// 统计随筛选联动，但不随状态变化 —— 状态切换本身就是按状态切分的。
// 高度控制在 110px 以内：这一页要看的是下面的列表，统计区再高表格就只剩半屏。
interface Props {
  summary: RunsSummary | null
  loading: boolean
  activeStatus?: string
  onPickStatus: (status?: string) => void
}

export default function RunStatCards({ summary: s, loading, activeStatus, onPickStatus }: Props) {
  const [showLatency, setShowLatency] = useState(false)
  const buckets = (s?.latency_buckets ?? []).map((b) => ({ x: b.label, value: b.count }))

  const metrics = [
    { key: 'rate', title: '成功率', value: formatPercent(s?.success_rate), sub: '不含取消与进行中', hint: '成功 / (成功 + 失败)' },
    { key: 'latency', title: '平均耗时', value: formatDuration(s?.avg_latency_ms), sub: `P95 ${formatDuration(s?.p95_latency_ms)}`, hint: '只统计已结束的运行；P95 = 95% 的运行快于这个值' },
    { key: 'tokens', title: 'Token', value: formatNumber(s?.total_tokens ?? 0), sub: `输入 ${formatNumber(s?.prompt_tokens ?? 0)} · 输出 ${formatNumber(s?.completion_tokens ?? 0)}` },
    { key: 'cost', title: '成本', value: formatCost(s?.total_cost ?? 0), sub: '各运行收尾时的快照合计' },
  ]
  // 卡住的没有计数：它是运行中的一个子集，汇总接口不单独统计
  const tabs: { key?: string; label: string; count?: number; danger?: boolean }[] = [
    { key: undefined, label: '全部', count: s?.total ?? 0 },
    { key: 'success', label: '成功', count: s?.success ?? 0 },
    { key: 'failed', label: '失败', count: s?.failed ?? 0, danger: true },
    { key: 'running', label: '运行中', count: s?.running ?? 0 },
    { key: 'awaiting_review', label: '待审核', count: s?.awaiting_review ?? 0 },
    { key: 'cancelled', label: '已取消', count: s?.cancelled ?? 0 },
    { key: 'stuck', label: '卡住' },
  ]

  return (
    <div className="flex flex-col gap-3">
      <StatCards items={metrics} loading={loading} cols={4} />
      <div className="flex items-center justify-between gap-2">
        <div role="group" aria-label="按状态筛选" className="flex min-w-0 items-center gap-1 overflow-x-auto [scrollbar-width:none]">
          {tabs.map((t) => {
            const active = activeStatus === t.key
            return (
              <button
                key={t.label}
                type="button"
                aria-pressed={active}
                onClick={() => onPickStatus(active ? undefined : t.key)}
                className={`inline-flex h-8 shrink-0 items-center gap-1.5 rounded-lg px-3 text-[13px] transition-colors ${active ? 'bg-primary font-medium text-primary-foreground' : 'text-muted-foreground hover:bg-accent hover:text-foreground'}`}
              >
                {t.label}
                {t.count !== undefined && !loading && (
                  <span className="tabular-nums" style={{ opacity: active ? 0.8 : undefined, color: !active && t.danger && t.count > 0 ? 'var(--danger)' : undefined }}>{formatNumber(t.count)}</span>
                )}
              </button>
            )
          })}
        </div>
        <Button size="md" variant="ghost" className="shrink-0" icon={<BarChart3 />} aria-expanded={showLatency} onClick={() => setShowLatency(!showLatency)}>
          <span className="hidden sm:inline">{showLatency ? '收起耗时分布' : '耗时分布'}</span>
        </Button>
      </div>

      {showLatency && (
        <ChartCard title="耗时分布" subtitle="已结束的运行" height={176} loading={loading} empty={!buckets.some((b) => b.value > 0)} emptyText="当前筛选下没有已结束的运行">
          <StackedBar data={buckets} height={176} />
        </ChartCard>
      )}
    </div>
  )
}
