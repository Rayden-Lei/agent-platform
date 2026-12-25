import { useState } from 'react'
import { Ban, CircleX, Redo2 } from 'lucide-react'
import { toast } from 'sonner'
import { cancelRun, markRunFailed, rerunRun, type RunDetail, type RunRow } from '../../api'
import Button from '../ui/Button'
import InlineConfirm from '../ui/InlineConfirm'
import { errorText } from '../../utils/errors'

// 单条运行的处置（docs/15 OP-10）：运行中的可取消，超过阈值仍在运行的可标记失败，结束了的工作流可用原入参重跑。
// 列表行与详情页共用。"取消"和"标记失败"都不能强行打断正在进行的外部调用，确认框里必须说清楚，
// 否则使用者会以为点完就不再花钱了。
interface Props {
  run: RunRow
  size?: 'sm' | 'md'
  onDone: () => void
}

// 编辑器里的试运行只能由发起人在编辑器里审批，运行记录里不给通过 / 拒绝（后端也会拒绝）
export const canReview = (run: RunRow) => run.status === 'awaiting_review' && run.source !== 'debug'

// 重跑需要当时的入参，只有详情接口返回 input，所以只在详情页出现
export function canRerun(run: RunDetail): boolean {
  const finished = run.status === 'success' || run.status === 'failed' || run.status === 'cancelled'
  // 试运行跑的是当时的草稿，重跑走的是线上版本，两回事；要再跑一次回编辑器
  return finished && run.workflow_id !== null && run.source !== 'debug' && typeof run.input?.inputs === 'object' && run.input.inputs !== null
}

export default function RunActions({ run, size = 'sm', onDone }: Props) {
  const [submitting, setSubmitting] = useState(false)
  if (run.status !== 'running') return null

  const submit = async (action: () => Promise<unknown>, done: string, failed: string) => {
    setSubmitting(true)
    try {
      await action()
      toast.success(done)
    } catch (e) {
      toast.error(errorText(e, failed))
    } finally {
      setSubmitting(false)
      onDone() // 失败也刷新：多半是它刚好结束了，列表里的状态已经过时
    }
  }

  return run.stuck ? (
    <InlineConfirm
      danger
      confirmLabel="标记失败"
      message={`把运行 #${run.id} 标记为失败？它已经运行很久没有结束，通常是服务重启后没有收尾。这里只改记录，不会中断仍在执行的外部调用。`}
      onConfirm={() => submit(() => markRunFailed(run.id), `运行 #${run.id} 已标记为失败`, '标记失败没有成功')}
    >
      <Button size={size} variant="danger" icon={<CircleX />} disabled={submitting}>{submitting ? '提交中…' : '标记失败'}</Button>
    </InlineConfirm>
  ) : (
    <InlineConfirm
      danger
      confirmLabel="取消运行"
      message={`取消运行 #${run.id}？对话会停在当前这段、已生成的内容保留；工作流在下一个节点开始前停下。正在进行的模型或接口调用不会被打断。`}
      onConfirm={() => submit(() => cancelRun(run.id), `运行 #${run.id} 已取消`, '取消运行失败')}
    >
      <Button size={size} variant="secondary" icon={<Ban />} disabled={submitting}>{submitting ? '提交中…' : '取消运行'}</Button>
    </InlineConfirm>
  )
}

export function RerunButton({ run, onStarted }: { run: RunDetail; onStarted: (runId: number) => void }) {
  const [submitting, setSubmitting] = useState(false)
  const rerun = async () => {
    setSubmitting(true)
    try {
      const { run_id } = await rerunRun(run.id)
      toast.success(`已重跑，新运行 #${run_id}`)
      onStarted(run_id)
    } catch (e) {
      toast.error(errorText(e, '重跑失败'))
    } finally {
      setSubmitting(false)
    }
  }
  return (
    <InlineConfirm
      confirmLabel="重跑"
      message={`用同样的入参重跑运行 #${run.id}？会按工作流当前的线上版本执行，产生一条新的运行记录和新的模型消耗。`}
      onConfirm={() => void rerun()}
    >
      <Button size="md" variant="secondary" icon={<Redo2 />} disabled={submitting}>{submitting ? '提交中…' : '重跑'}</Button>
    </InlineConfirm>
  )
}
