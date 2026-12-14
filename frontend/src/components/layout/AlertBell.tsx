import { useCallback, useEffect, useState, type ReactNode } from 'react'
import { Bell, Info, OctagonX, TriangleAlert } from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import { toast } from 'sonner'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/shadcn/popover'
import { Skeleton } from '@/components/shadcn/skeleton'
import TimeCell from '../common/TimeCell'
import { STATUS } from '../../constants/status'
import { getAlertUnreadCount, listAlerts, markAlertRead, markAllAlertsRead, type AlertRow } from '../../api'
import { errorText } from '../../utils/errors'

// 顶栏通知铃铛（docs/15 OP-11，D-42 的站内通知部分）。
//
// 未读数：每 60 秒静默刷新，页面不可见时暂停（visibilitychange），回到可见立即补一次，卸载时清理；
// 只取计数、不拉列表，轮询成本是一条走索引的 COUNT。
// 列表：点开时才拉最近 20 条（三态互斥：加载 / 失败可重试 / 空），未读加粗；点一条先标已读再跳 link；
// 底部"全部已读"幂等。
// 只对 admin / developer 渲染（由 AppLayout 按角色判断），caller 看不到这个入口。
const POLL_MS = 60_000
const RECENT = 20

export default function AlertBell() {
  const navigate = useNavigate()
  const [open, setOpen] = useState(false)
  const [count, setCount] = useState(0)
  const [countError, setCountError] = useState<string | null>(null)
  const [items, setItems] = useState<AlertRow[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // 只刷新未读数：失败只记状态（不弹 toast，避免后台轮询每 60 秒打扰一次），下次成功自动清掉
  const refreshCount = useCallback(async () => {
    try {
      const r = await getAlertUnreadCount()
      setCount(r.count)
      setCountError(null)
    } catch (e) {
      setCountError(errorText(e, '获取未读告警失败'))
    }
  }, [])

  useEffect(() => {
    void refreshCount()
    const timer = setInterval(() => {
      if (document.visibilityState === 'visible') void refreshCount()
    }, POLL_MS)
    const onVisible = () => {
      if (document.visibilityState === 'visible') void refreshCount()
    }
    document.addEventListener('visibilitychange', onVisible)
    return () => {
      clearInterval(timer)
      document.removeEventListener('visibilitychange', onVisible)
    }
  }, [refreshCount])

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const page = await listAlerts({ page: 1, page_size: RECENT })
      setItems(page.items)
    } catch (e) {
      setItems([])
      setError(errorText(e, '获取告警失败'))
    } finally {
      setLoading(false)
    }
  }, [])

  // 打开时拉最新一页并顺手刷新未读数（轮询 60 秒一次，打开时的计数可能已过期）；
  // 关闭保留旧列表，下次打开先用 loading 遮住，避免闪一下过期内容
  const onOpenChange = (next: boolean) => {
    setOpen(next)
    if (next) {
      void load()
      void refreshCount()
    }
  }

  const onItemClick = async (alert: AlertRow) => {
    if (!alert.is_read) {
      try {
        await markAlertRead(alert.id)
        setItems((prev) => prev.map((x) => (x.id === alert.id ? { ...x, is_read: true } : x)))
        setCount((c) => Math.max(0, c - 1))
      } catch (e) {
        toast.error(errorText(e, '标记已读失败'))
      }
    }
    setOpen(false)
    if (alert.link) navigate(alert.link)
  }

  const onReadAll = async () => {
    try {
      await markAllAlertsRead()
      setItems((prev) => prev.map((x) => ({ ...x, is_read: true })))
      setCount(0)
    } catch (e) {
      toast.error(errorText(e, '标记全部已读失败'))
    }
  }

  // 有未读时按钮高亮一点，让"有新告警"在顶栏里看得出来
  const hasUnread = count > 0
  // "全部已读"按服务端全部未读生效：计数可能比列表旧（轮询间隔内新来的告警），列表只有最近 20 条，两头任一有未读就可点
  const canReadAll = hasUnread || items.some((a) => !a.is_read)
  return (
    <Popover open={open} onOpenChange={onOpenChange}>
      <PopoverTrigger asChild>
        <button
          type="button"
          aria-label={hasUnread ? `有 ${count} 条未读告警，点开查看` : '通知'}
          title={hasUnread ? `有 ${count} 条未读告警` : '通知'}
          className="relative flex h-9 items-center rounded-lg px-1.5 transition-colors hover:bg-accent"
        >
          <Bell className="size-4" style={{ color: hasUnread ? 'var(--fg)' : 'var(--fg-muted)' }} />
          {hasUnread && (
            <span
              className="absolute right-0 top-0.5 flex items-center justify-center rounded-full text-[9px] font-semibold leading-none text-white"
              style={{ background: 'var(--danger)', height: 13, minWidth: 13, paddingInline: 3 }}
            >
              {count > 99 ? '99+' : count}
            </span>
          )}
        </button>
      </PopoverTrigger>
      {/* 手机上按屏宽铺开、两侧各留 8px（collisionPadding），不再挂在铃铛下面往左偏出一截 */}
      <PopoverContent align="end" collisionPadding={8} className="w-[380px] max-w-[calc(100vw-16px)] overflow-hidden rounded-2xl p-0">
        <div className="flex items-center justify-between gap-3 border-b border-border py-1.5 pl-4 pr-2">
          <span className="flex items-center gap-2 text-[15px] font-semibold" style={{ color: 'var(--fg)' }}>
            通知
            {hasUnread && (
              <span className="rounded-full px-1.5 text-[11.5px] font-medium leading-[18px]" style={{ background: 'var(--danger-soft)', color: 'var(--danger)' }}>
                {count > 99 ? '99+' : count}
              </span>
            )}
          </span>
          <button
            type="button"
            onClick={onReadAll}
            disabled={!canReadAll}
            className="h-9 rounded-lg px-2.5 text-[13px] text-primary transition-colors hover:bg-accent disabled:cursor-not-allowed disabled:opacity-40 [@media(pointer:coarse)]:min-h-11"
          >
            全部已读
          </button>
        </div>

        {/* 三态互斥：加载中 / 失败（可重试）/ 空；只有成功且非空才渲染列表 */}
        {loading ? (
          <div className="flex flex-col gap-4 px-4 py-4" aria-busy="true" aria-label="正在加载通知">
            {[0, 1, 2].map((i) => (
              <div key={i} className="flex items-start gap-3">
                <Skeleton className="size-8 shrink-0 rounded-full" />
                <div className="flex flex-1 flex-col gap-1.5 pt-1">
                  <Skeleton className="h-3.5" style={{ width: i === 1 ? '58%' : '78%' }} />
                  <Skeleton className="h-3 w-20" />
                </div>
              </div>
            ))}
          </div>
        ) : error ? (
          <div className="flex flex-col items-center gap-2 px-4 py-8 text-center">
            <span className="text-[13px]" style={{ color: 'var(--danger)' }}>{error}</span>
            <button type="button" onClick={() => void load()} className="h-9 rounded-lg px-3 text-[13px] text-primary hover:bg-accent">
              重试
            </button>
          </div>
        ) : items.length === 0 ? (
          <div className="flex flex-col items-center gap-2 px-4 py-10 text-center">
            <Bell className="size-6" style={{ color: 'var(--fg-subtle)' }} aria-hidden="true" />
            <span className="text-[13px]" style={{ color: 'var(--fg-muted)' }}>{countError || '暂无通知，有异常会第一时间出现在这里'}</span>
          </div>
        ) : (
          <ul className="m-0 flex max-h-[min(60vh,520px)] list-none flex-col overflow-y-auto overscroll-contain p-0">
            {items.map((a, i) => <AlertItem key={a.id} alert={a} divided={i > 0} onClick={() => void onItemClick(a)} />)}
          </ul>
        )}
      </PopoverContent>
    </Popover>
  )
}

// 级别用"语义色圆底 + 图标"表达，三种图标形状各不相同（不只靠颜色区分）；文案仍取 constants/status 的 alertSeverity，
// 给读屏与悬停提示用。原来每行右上角一个"警告"文字胶囊，一屏全是同样的橙色标签，信息量为零还很吵
const SEVERITY_LOOK: Record<AlertRow['severity'], { icon: ReactNode; color: string; bg: string }> = {
  error: { icon: <OctagonX />, color: 'var(--danger)', bg: 'var(--danger-soft)' },
  warning: { icon: <TriangleAlert />, color: 'var(--warning)', bg: 'var(--warning-soft)' },
  info: { icon: <Info />, color: 'var(--info)', bg: 'var(--info-soft)' },
}

function AlertItem({ alert: a, divided, onClick }: { alert: AlertRow; divided: boolean; onClick: () => void }) {
  const look = SEVERITY_LOOK[a.severity] ?? SEVERITY_LOOK.info
  const severityLabel = STATUS.alertSeverity[a.severity]?.label ?? a.severity
  return (
    <li className="relative">
      {/* 行间分隔线从文字左缘开始（16 内边距 + 32 图标 + 12 间距 = 60px） */}
      {divided && <span aria-hidden="true" className="pointer-events-none absolute left-[60px] right-0 top-0 h-px" style={{ background: 'var(--border)' }} />}
      <button
        type="button"
        onClick={onClick}
        className="flex w-full items-start gap-3 px-4 py-3 text-left transition-colors hover:bg-accent active:bg-accent"
      >
        <span
          role="img"
          aria-label={severityLabel}
          title={severityLabel}
          className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-full [&>svg]:size-4"
          style={{ background: look.bg, color: look.color }}
        >
          {look.icon}
        </span>
        <span className="flex min-w-0 flex-1 flex-col gap-0.5">
          <span className="flex items-start gap-2">
            <span
              className={`min-w-0 flex-1 break-words text-[14px] leading-snug ${a.is_read ? '' : 'font-semibold'}`}
              style={{ color: a.is_read ? 'var(--fg-muted)' : 'var(--fg)' }}
            >
              {a.title}
            </span>
            {!a.is_read && (
              <span className="mt-1.5 size-2 shrink-0 rounded-full" style={{ background: 'var(--accent)' }}>
                <span className="sr-only">未读</span>
              </span>
            )}
          </span>
          {a.detail && (
            <span className="line-clamp-2 break-words text-[12.5px] leading-relaxed" style={{ color: 'var(--fg-muted)' }}>
              {a.detail}
            </span>
          )}
          <span className="flex items-center gap-1.5 text-[12px]" style={{ color: 'var(--fg-subtle)' }}>
            <TimeCell value={a.last_at} mode="relative" />
            {/* 只发生过一次时不写次数："共发生 1 次"每行都有，是噪音 */}
            {a.occurrences > 1 && (
              <>
                <span aria-hidden="true">·</span>
                <span>共 {a.occurrences} 次</span>
              </>
            )}
          </span>
        </span>
      </button>
    </li>
  )
}
