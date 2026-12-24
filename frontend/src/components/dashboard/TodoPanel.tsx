import { ChevronRight, CircleCheck } from 'lucide-react'
import { Link } from 'react-router-dom'
import { Skeleton } from '@/components/shadcn/skeleton'
import type { StatsOverview } from '../../api'
import Panel from '../ui/Panel'

// 待处理：只列真有事的项，点开直达对应筛选；没事的合成一行带过。
// 此前八项全列、六项是灰色的 0，真正要处理的两项淹没在里面。
interface Props { pending: StatsOverview['pending'] | null; loading: boolean }

const ITEMS: { key: keyof StatsOverview['pending']; label: string; to: string; danger?: boolean; hint?: string }[] = [
  { key: 'awaiting_review', label: '待人工审核', to: '/runs?status=awaiting_review', hint: '工作流停在审核节点，等你通过或拒绝' },
  { key: 'failed_today', label: '今日失败的运行', to: '/runs?status=failed', danger: true, hint: '查看错误原因与节点日志' },
  { key: 'stuck_running', label: '疑似卡住的运行', to: '/runs?stuck=true', danger: true, hint: '很久没有结束，可以批量标记失败' },
  { key: 'open_breakers', label: '熔断中的模型', to: '/models', danger: true, hint: '连续失败被暂停，连通测试成功即恢复' },
  { key: 'unregistered_schedules', label: '没有生效的定时任务', to: '/schedules', danger: true, hint: '启用了但没有排上，通常是执行时间写错' },
  { key: 'failed_documents', label: '解析失败的文档', to: '/knowledge-bases', danger: true, hint: '在知识库里查看原因并重新解析' },
  { key: 'running', label: '进行中的运行', to: '/runs?status=running' },
  { key: 'processing_documents', label: '处理中的文档', to: '/knowledge-bases' },
]

export default function TodoPanel({ pending, loading }: Props) {
  const active = ITEMS.filter((item) => (pending?.[item.key] ?? 0) > 0)
  return (
    <Panel title="待处理" flush className="h-full">
      {loading ? (
        <div className="flex flex-col gap-4 p-4">{[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-4 w-full" />)}</div>
      ) : active.length === 0 ? (
        <div className="flex h-full flex-col items-center justify-center gap-2 px-4 py-10 text-center text-[13px] text-muted-foreground">
          <CircleCheck className="size-5" style={{ color: 'var(--success)' }} aria-hidden="true" />
          没有需要处理的事项
        </div>
      ) : (
        <ul className="m-0 list-none p-0">
          {active.map((item) => (
            <li key={item.key} className="border-b border-border last:border-0">
              <Link to={item.to} className="flex items-center gap-3 px-4 py-2.5 transition-colors hover:bg-accent/60">
                <span className="min-w-6 shrink-0 text-[18px] font-semibold leading-6 tabular-nums" style={{ color: item.danger ? 'var(--danger)' : 'var(--fg)' }}>{pending?.[item.key]}</span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-[13px] text-foreground">{item.label}</span>
                  {item.hint && <span className="block truncate text-[12px] text-muted-foreground">{item.hint}</span>}
                </span>
                <ChevronRight className="size-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
              </Link>
            </li>
          ))}
        </ul>
      )}
    </Panel>
  )
}
