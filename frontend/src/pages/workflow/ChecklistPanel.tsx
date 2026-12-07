import { AlertTriangle, CircleAlert, CircleCheck } from 'lucide-react'
import type { WorkflowIssue } from '../../api'
import Badge from '../../components/ui/Badge'
import EmptyState from '../../components/common/EmptyState'

// 检查清单面板（docs/15 WF-03）：列出图的问题，点一项选中并定位到对应节点。
// 没有 node_id 的项（如"没有开始节点""悬空连线"）不可点 —— 它们不对应画布上的某个节点。
interface Props {
  errors: WorkflowIssue[]
  warnings: WorkflowIssue[]
  error: string | null
  loading: boolean
  onLocate: (nodeId: string) => void
}

function IssueList({ items, tone, onLocate }: {
  items: WorkflowIssue[]
  tone: 'error' | 'warning'
  onLocate: (nodeId: string) => void
}) {
  if (!items.length) return null
  return (
    <div className="flex flex-col gap-1">
      {items.map((item, i) => {
        const clickable = !!item.node_id
        return (
          <button
            key={`${item.code}-${item.node_id ?? 'x'}-${i}`}
            type="button"
            disabled={!clickable}
            onClick={() => clickable && onLocate(item.node_id as string)}
            className={`flex w-full items-start gap-2 rounded-lg border border-border px-2.5 py-2 text-left ${
              clickable ? 'cursor-pointer hover:bg-accent' : 'cursor-default'
            }`}
          >
            <span className="mt-[1px] shrink-0" style={{ color: tone === 'error' ? 'var(--danger)' : 'var(--warning)' }}>
              {tone === 'error' ? <CircleAlert className="size-3.5" /> : <AlertTriangle className="size-3.5" />}
            </span>
            <span className="min-w-0 flex-1">
              <span className="block text-[12.5px] leading-snug" style={{ color: 'var(--fg)' }}>{item.message}</span>
              <span className="mt-0.5 block text-[11px]" style={{ color: 'var(--fg-subtle)' }}>
                {item.code}{clickable ? ' · 点击定位到节点' : ''}
              </span>
            </span>
          </button>
        )
      })}
    </div>
  )
}

// 面板内容（不含抽屉外壳）：外壳由编辑器的检查清单抽屉提供
export default function ChecklistPanel({ errors, warnings, error, loading, onLocate }: Props) {
  if (error) {
    return (
      <div className="flex flex-col gap-2">
        <p className="m-0 text-[12.5px] text-destructive">检查清单获取失败：{error}</p>
        <p className="m-0 text-[12px] text-muted-foreground">保存与发布不受影响，发布时服务端会再校验一次。</p>
      </div>
    )
  }
  if (loading && !errors.length && !warnings.length) {
    return <p className="m-0 text-[12.5px] text-muted-foreground">正在检查…</p>
  }
  if (!errors.length && !warnings.length) {
    return (
      <div className="flex flex-col items-center gap-2 py-4">
        <span style={{ color: 'var(--success)' }}><CircleCheck className="size-6" /></span>
        <EmptyState description="这张图没有发现问题：结构完整、必填项都填了、引用的对象都在。" />
      </div>
    )
  }
  return (
    <div className="flex flex-col gap-3">
      {errors.length > 0 && (
        <section className="flex flex-col gap-1.5">
          <div className="flex items-center gap-2">
            <span className="text-[12.5px] font-medium" style={{ color: 'var(--fg)' }}>必须修复</span>
            <Badge tone="danger">{errors.length} 项</Badge>
            <span className="text-[11.5px] text-muted-foreground">发布与试运行会被拦下</span>
          </div>
          <IssueList items={errors} tone="error" onLocate={onLocate} />
        </section>
      )}
      {warnings.length > 0 && (
        <section className="flex flex-col gap-1.5">
          <div className="flex items-center gap-2">
            <span className="text-[12.5px] font-medium" style={{ color: 'var(--fg)' }}>建议检查</span>
            <Badge tone="warning">{warnings.length} 项</Badge>
            <span className="text-[11.5px] text-muted-foreground">不拦发布，但运行可能提前结束</span>
          </div>
          <IssueList items={warnings} tone="warning" onLocate={onLocate} />
        </section>
      )}
    </div>
  )
}

// 顶栏按钮的徽标：错误数 / 警告数（没有就不显示数字，只留"检查清单"文案）
export function ChecklistBadge({ errorCount, warningCount }: { errorCount: number; warningCount: number }) {
  if (!errorCount && !warningCount) return null
  return (
    <span className="ml-1 inline-flex items-center gap-1">
      {errorCount > 0 && <Badge tone="danger">{errorCount}</Badge>}
      {warningCount > 0 && <Badge tone="warning">{warningCount}</Badge>}
    </span>
  )
}
