import { useMemo } from 'react'
import { Skeleton } from '@/components/shadcn/skeleton'
import type { SystemStatus } from '../../api'
import { dayjs, formatDateTime, formatDuration } from '../../utils/time'
import EmptyState from '../common/EmptyState'
import ErrorState from '../common/ErrorState'
import ResourceLink from '../common/ResourceLink'
import StatusTag from '../common/StatusTag'
import StatusCard, { StatusRow, type StatusTone } from './StatusCard'

// 系统状态页签（docs/15 OP-16）：把 /system/status 已经返回、以前页面没展示的运行状态卡片化。
// 取数由页面负责（打开页签取一次 + 手动刷新，不轮询），本组件只渲染；degraded 里的项对应卡片标"降级"。
interface Props {
  status: SystemStatus | null
  loading: boolean
  error: string | null
  onRetry: () => void
}

// 已有卡片的降级 item；其余（如 sandbox）在底部"其他降级"里兜底展示，不丢信息
const CARD_ITEMS = new Set(['embedding', 'rerank', 'login_guard', 'rate_limit', 'model_breaker', 'database', 'scheduler', 'kb_unsearchable', 'client_ip'])

const yesNo = (value: boolean) => (value ? '是' : '否')

function LastError({ error }: { error: { at: string; error: string } | null }) {
  if (!error) return <>无</>
  return <>{formatDateTime(error.at)}：{error.error}</>
}

export default function SystemStatusTab({ status, loading, error, onRetry }: Props) {
  // 同一 item 的多条降级原因都保留（比如多个知识库不可检索）
  const messages = useMemo(() => {
    const out: Record<string, string[]> = {}
    for (const item of status?.degraded ?? []) (out[item.item] ??= []).push(item.message)
    return out
  }, [status])

  if (loading && !status) {
    return (
      <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
        {[0, 1, 2].map((i) => (
          <div key={i} className="flex flex-col gap-2.5 rounded-xl border border-border bg-card p-4">
            <Skeleton className="h-4 w-24" />
            <Skeleton className="h-3 w-full" />
            <Skeleton className="h-3 w-3/4" />
          </div>
        ))}
      </div>
    )
  }
  // 已有数据时不因一次刷新失败整屏退成错误页：顶栏降级角标每 60 秒轮询同一个 store，网络抖一下就会带上 error
  if (error && !status) return <ErrorState message={error} onRetry={onRetry} />
  if (!status) return <EmptyState description="还没有取到系统状态。点上方「刷新」重新获取。" />

  const tone = (item: string, fallback: StatusTone): StatusTone => (messages[item]?.length ? 'degraded' : fallback)
  const degradedHere = (item: string) => messages[item] ?? []
  const sched = status.scheduler
  const embedding = status.embedding
  const rerank = status.rerank
  const loginGuard = status.login_guard
  const rateLimit = status.rate_limit
  const kbs = status.unsearchable_kbs
  const otherDegraded = status.degraded.filter((d) => !CARD_ITEMS.has(d.item))

  return (
    <div className="grid grid-cols-1 items-start gap-3 md:grid-cols-2 2xl:grid-cols-3">
      <StatusCard title="应用" tone="ok">
        <StatusRow label="版本">{status.version ?? <span className="text-muted-foreground">未设置</span>}</StatusRow>
        <StatusRow label="启动时间">{formatDateTime(status.started_at)}</StatusRow>
        {/* 取数那一刻算的时长，不随时间走（页签不轮询）；点"刷新"会更新 */}
        <StatusRow label="已运行（取数时）">{formatDuration(dayjs().diff(dayjs(status.started_at)))}</StatusRow>
      </StatusCard>

      <StatusCard title="数据库" tone={tone('database', status.database.ok ? 'ok' : 'degraded')} messages={degradedHere('database')}>
        <StatusRow label="连接">{status.database.ok ? '正常' : '不可用'}</StatusRow>
        {status.database.reason && <StatusRow label="原因">{status.database.reason}</StatusRow>}
      </StatusCard>

      <StatusCard
        title="向量服务"
        tone={tone('embedding', embedding.mode === 'model' ? 'ok' : 'unconfigured')}
        messages={degradedHere('embedding')}
      >
        <StatusRow label="模式">{embedding.mode === 'model' ? '向量模型' : '本地 hash 兜底'}</StatusRow>
        <StatusRow label="模型">{embedding.model || '-'}</StatusRow>
        <StatusRow label="维度">{embedding.dim}</StatusRow>
        <StatusRow label="最近错误"><LastError error={embedding.last_error} /></StatusRow>
      </StatusCard>

      <StatusCard
        title="重排"
        tone={tone('rerank', rerank.configured ? 'ok' : 'unconfigured')}
        messages={degradedHere('rerank')}
      >
        <StatusRow label="模式">{rerank.mode === 'model' ? '模型重排' : '词法兜底'}</StatusRow>
        <StatusRow label="服务商">{rerank.provider || '未设置'}</StatusRow>
        <StatusRow label="模型">{rerank.model || '未设置'}</StatusRow>
        <StatusRow label="最近错误"><LastError error={rerank.last_error} /></StatusRow>
      </StatusCard>

      <StatusCard title="登录防护" tone={tone('login_guard', loginGuard.enabled ? 'ok' : 'degraded')} messages={degradedHere('login_guard')}>
        <StatusRow label="启用">{yesNo(loginGuard.enabled)}</StatusRow>
        <StatusRow label="失败次数上限">{loginGuard.max_fail}</StatusRow>
        <StatusRow label="锁定秒数">{loginGuard.lock_seconds}</StatusRow>
        {loginGuard.reason && <StatusRow label="原因">{loginGuard.reason}</StatusRow>}
      </StatusCard>

      <StatusCard
        title="入口限流"
        tone={tone('rate_limit', rateLimit.configured ? 'ok' : 'unconfigured')}
        messages={degradedHere('rate_limit')}
      >
        <StatusRow label="状态">
          {!rateLimit.configured ? '未配置（关闭）' : rateLimit.enabled ? '生效' : '降级'}
        </StatusRow>
        <StatusRow label="公开入口">{rateLimit.public_fail_closed ? '拒绝访问（fail-closed）' : '放行'}</StatusRow>
        <StatusRow label="fail-closed 范围">{rateLimit.fail_closed_scopes.length ? rateLimit.fail_closed_scopes.join('、') : '无'}</StatusRow>
        <StatusRow label="每分钟上限">
          {`用户 ${rateLimit.user_per_minute} / IP ${rateLimit.ip_per_minute} / API Key ${rateLimit.api_key_per_minute}`}
        </StatusRow>
      </StatusCard>

      <StatusCard title="调度器" tone={tone('scheduler', sched.running ? 'ok' : 'degraded')} messages={degradedHere('scheduler')}>
        <StatusRow label="运行中">{yesNo(sched.running)}</StatusRow>
        <StatusRow label="主实例">{sched.is_leader === null ? '未启动' : sched.is_leader ? '是' : '否（从实例）'}</StatusRow>
        <StatusRow label="周期任务">{sched.periodic_jobs}</StatusRow>
        <StatusRow label="系统任务">{sched.system_jobs.length}</StatusRow>
        <StatusRow label="手动任务">{sched.manual_jobs}</StatusRow>
        <StatusRow label="系统任务下次运行">
          {sched.system_jobs.length === 0 ? '无' : (
            <span className="flex flex-col items-end gap-0.5">
              {sched.system_jobs.map((job) => (
                <span key={job.id}>{job.id}：{formatDateTime(job.next_run_at)}</span>
              ))}
            </span>
          )}
        </StatusRow>
      </StatusCard>

      {/* 后端只把 open 计入 degraded；half_open（熔断探测中）也不是"正常"，有任一熔断器就标降级，免得徽章与行内自相矛盾 */}
      <StatusCard title="模型熔断" tone={tone('model_breaker', status.model_breakers.length ? 'degraded' : 'ok')} messages={degradedHere('model_breaker')}>
        <StatusRow label="熔断中的模型">
          {status.model_breakers.length === 0 ? '没有熔断中的模型' : (
            <span className="flex flex-col items-end gap-1">
              {status.model_breakers.map((b) => (
                <span key={b.model_id} className="flex flex-wrap items-center justify-end gap-1.5">
                  <span>{b.name}</span>
                  <StatusTag domain="breaker" value={b.state} />
                  <span className="text-[12px] text-muted-foreground">{b.consecutive_failures} 次失败 / {b.retry_after_seconds} 秒后重试</span>
                </span>
              ))}
            </span>
          )}
        </StatusRow>
      </StatusCard>

      <StatusCard title="客户端 IP 解析" tone={tone('client_ip', status.client_ip.ok ? 'ok' : 'degraded')} messages={degradedHere('client_ip')}>
        <StatusRow label="可信代理">{yesNo(status.client_ip.trusted_proxy)}</StatusRow>
        <StatusRow label="收到 X-Real-IP">{status.client_ip.real_ip_header ? '可信' : '无 / 不合法'}</StatusRow>
        <StatusRow label="本次来源">{status.client_ip.resolved || '-'}</StatusRow>
      </StatusCard>

      <StatusCard
        title="不可检索的知识库"
        tone={tone('kb_unsearchable', kbs.total === 0 ? 'ok' : 'degraded')}
        messages={degradedHere('kb_unsearchable')}
      >
        <StatusRow label="数量">{kbs.total === 0 ? '全部可检索' : `${kbs.total} 个`}</StatusRow>
        {kbs.items.length > 0 && (
          <StatusRow label="清单">
            <span className="flex flex-col items-end gap-1">
              {kbs.items.map((kb) => (
                <span key={kb.id} className="flex flex-wrap items-center justify-end gap-1.5">
                  <ResourceLink type="kb" id={kb.id} name={kb.name} />
                  <span className="text-[12px] text-muted-foreground">{kb.reason}</span>
                </span>
              ))}
              {kbs.truncated > 0 && (
                <span className="text-[12px] text-muted-foreground">还有 {kbs.truncated} 个未列出</span>
              )}
            </span>
          </StatusRow>
        )}
      </StatusCard>

      {otherDegraded.length > 0 && (
        <StatusCard title="其他降级项" tone="degraded" messages={otherDegraded.map((d) => `${d.item}：${d.message}`)} />
      )}
    </div>
  )
}
