import type { ReactNode } from 'react'
import { AlertTriangle, CircleCheck, Info, XCircle } from 'lucide-react'
import { cn } from 'cn'

// 提示条：页面里需要停下来看一眼的说明（引用失效、运行失败、待审核）。颜色之外同时有图标，不靠颜色单独表意。
type Tone = 'info' | 'success' | 'warning' | 'error'
interface Props {
  tone?: Tone
  title: ReactNode
  children?: ReactNode
  /** 右侧的处理入口（去绑定、重新解析） */
  action?: ReactNode
  className?: string
}

const TONES: Record<Tone, { icon: typeof Info; color: string }> = {
  info: { icon: Info, color: 'var(--info)' },
  success: { icon: CircleCheck, color: 'var(--success)' },
  warning: { icon: AlertTriangle, color: 'var(--warning)' },
  error: { icon: XCircle, color: 'var(--danger)' },
}
// 底色按面板色调出来，不用半透明的 *-soft：半透明的橙叠在带蓝光斑的页面背景上会发灰发褐
const tint = (color: string, percent: number, base: string) => `color-mix(in srgb, ${color} ${percent}%, ${base})`

export default function Notice({ tone = 'warning', title, children, action, className }: Props) {
  const { icon: Icon, color } = TONES[tone]
  return (
    <div role={tone === 'error' ? 'alert' : 'status'} className={cn('flex items-start gap-2.5 rounded-xl border px-3.5 py-2.5', className)}
      style={{ background: tint(color, 7, 'var(--bg-elev)'), borderColor: tint(color, 24, 'var(--border)') }}>
      <Icon className="mt-[3px] size-4 shrink-0" style={{ color }} aria-hidden="true" />
      <div className="min-w-0 flex-1">
        <p className="m-0 text-[13px] leading-[22px] font-medium text-foreground">{title}</p>
        {children && <div className="mt-0.5 text-[12.5px] leading-relaxed text-muted-foreground">{children}</div>}
      </div>
      {action && <div className="shrink-0">{action}</div>}
    </div>
  )
}
