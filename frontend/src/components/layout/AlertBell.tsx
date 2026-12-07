import { useCallback, useEffect, useState } from 'react'
import { Bell } from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import { toast } from 'sonner'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/shadcn/popover'
import StatusTag from '../common/StatusTag'
import TimeCell from '../common/TimeCell'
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
      <PopoverContent align="end" className="w-[380px] max-w-[calc(100vw-24px)] p-0">
        <div className="flex items-center justify-between gap-3 border-b border-border px-3.5 py-2.5">
          <span className="text-[13px] font-medium">通知</span>
          <button
            type="button"
            onClick={onReadAll}
            disabled={!canReadAll}
            className="rounded px-1.5 py-1 text-[11.5px] text-primary hover:bg-accent disabled:cursor-not-allowed disabled:opacity-40"
          >
            全部已读
          </button>
        </div>

        {/* 三态互斥：加载中 / 失败（可重试）/ 空；只有成功且非空才渲染列表 */}
        {loading ? (
          <div className="px-3.5 py-8 text-center text-[12px]" style={{ color: 'var(--fg-muted)' }}>正在加载…</div>
        ) : error ? (
          <div className="flex flex-col items-center gap-2 px-3.5 py-8 text-center">
            <span className="text-[12px]" style={{ color: 'var(--danger)' }}>{error}</span>
            <button type="button" onClick={() => void load()} className="rounded px-2 py-1 text-[11.5px] text-primary hover:bg-accent">
              重试
            </button>
          </div>
        ) : items.length === 0 ? (
          <div className="px-3.5 py-8 text-center text-[12px]" style={{ color: 'var(--fg-muted)' }}>
            {countError || '暂无通知'}
          </div>
        ) : (
          <ul className="m-0 flex max-h-[60vh] list-none flex-col overflow-y-auto p-0">
            {items.map((a) => (
              <li key={a.id} className="border-b border-border last:border-b-0">
                <button
                  type="button"
                  onClick={() => void onItemClick(a)}
                  className="flex w-full flex-col gap-1 px-3.5 py-2.5 text-left transition-colors hover:bg-accent"
                >
                  <div className="flex items-start justify-between gap-2">
                    <span
                      className={`break-words text-[12.5px] ${a.is_read ? '' : 'font-semibold'}`}
                      style={{ color: a.is_read ? 'var(--fg-muted)' : 'var(--fg)' }}
                    >
                      {a.title}
                    </span>
                    <StatusTag domain="alertSeverity" value={a.severity} style={{ flexShrink: 0 }} />
                  </div>
                  {a.detail && (
                    <span className="line-clamp-2 break-words text-[11.5px] leading-relaxed" style={{ color: 'var(--fg-muted)' }}>
                      {a.detail}
                    </span>
                  )}
                  <span className="flex items-center gap-2 text-[11px]" style={{ color: 'var(--fg-subtle)' }}>
                    <TimeCell value={a.last_at} mode="relative" />
                    <span>共发生 {a.occurrences} 次</span>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </PopoverContent>
    </Popover>
  )
}
