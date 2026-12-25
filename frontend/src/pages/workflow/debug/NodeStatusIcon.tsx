import { Ban, Check, CircleDashed, LoaderCircle, Pause, TriangleAlert, X } from 'lucide-react'
import { STATUS } from '../../../constants/status'

// 节点运行状态的小图标：画布角标与节点列表共用；形状不同，不只靠颜色区分。
const ICONS: Record<string, { icon: typeof Check; color: string; spin?: boolean }> = {
  running: { icon: LoaderCircle, color: 'var(--info)', spin: true },
  success: { icon: Check, color: 'var(--success)' },
  failed: { icon: X, color: 'var(--danger)' },
  exception: { icon: TriangleAlert, color: 'var(--warning)' },
  awaiting_review: { icon: Pause, color: 'var(--warning)' },
  cancelled: { icon: Ban, color: 'var(--fg-subtle)' },
}

export const nodeStatusColor = (status: string) => ICONS[status]?.color ?? 'var(--fg-subtle)'

export default function NodeStatusIcon({ status, className = 'size-3.5' }: { status: string; className?: string }) {
  const { icon: Icon, color, spin } = ICONS[status] ?? { icon: CircleDashed, color: 'var(--fg-subtle)' }
  return <Icon role="img" aria-label={STATUS.nodeStatus[status]?.label ?? STATUS.run[status]?.label ?? status} className={`${className} shrink-0 ${spin ? 'motion-safe:animate-spin' : ''}`} style={{ color }} strokeWidth={2.5} />
}
