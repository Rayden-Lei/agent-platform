import { useState } from 'react'
import { toast } from "sonner"
import { resumeWorkflow, type RunRow } from '../../api'
import { errorText } from '../../utils/errors'

export type ReviewDecision = 'approved' | 'rejected'
export interface ReviewTarget { run: Pick<RunRow, 'id' | 'workflow_id'>; decision: ReviewDecision }

// 人工审核：点"通过 / 拒绝"先弹审批意见框（ReviewDialog），确认后把结论与意见提交给后端，恢复被中断的工作流；
// 成功后由调用方刷新列表或详情。调用方要渲染 <ReviewDialog {...dialog} />。
export function useReview(onDone?: () => void) {
  const [reviewing, setReviewing] = useState<number | null>(null)
  const [target, setTarget] = useState<ReviewTarget | null>(null)

  const review = (run: ReviewTarget['run'], decision: ReviewDecision) => {
    if (run.workflow_id) setTarget({ run, decision })
  }

  const submit = async (comment: string) => {
    if (!target?.run.workflow_id) return
    const { run, decision } = target
    const note = comment.trim()
    setReviewing(run.id)
    try {
      await resumeWorkflow(run.workflow_id!, run.id, note ? { decision, comment: note } : { decision })
      toast.success(decision === 'approved' ? '已通过，工作流继续执行' : '已驳回')
      setTarget(null)
      onDone?.()
    } catch (e) {
      // 失败不关弹窗：意见可能写了一大段，关掉就丢了
      toast.error(errorText(e, '提交审核结果失败'))
    } finally {
      setReviewing(null)
    }
  }

  const dialog = { target, submitting: reviewing !== null, onSubmit: submit, onCancel: () => setTarget(null) }
  return { reviewing, review, dialog }
}
