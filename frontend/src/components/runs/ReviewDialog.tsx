import { useState } from 'react'
import { Textarea } from '@/components/shadcn/textarea'
import Modal from '../ui/Modal'
import Button from '../ui/Button'
import type { ReviewTarget } from './useReview'

// 人工审核的审批意见弹窗（docs/15 WF-11）：意见随结论写进审计（detail.comment）；驳回且没画驳回分支时流程终止，
// 意见还会写进运行的错误原因，提交人在运行记录里能看到"为什么被拒"。意见选填，上限与续跑接口 comment 的 max_length 一致。
const COMMENT_MAX_LENGTH = 1000

interface Props {
  target: ReviewTarget | null
  submitting: boolean
  onSubmit: (comment: string) => void
  onCancel: () => void
}

function ReviewForm({ target, submitting, onSubmit, onCancel }: Props & { target: ReviewTarget }) {
  const [comment, setComment] = useState('')
  const approved = target.decision === 'approved'
  return (
    <Modal
      open
      size="sm"
      title={approved ? `通过运行 #${target.run.id} 的审核` : `驳回运行 #${target.run.id}`}
      description={approved
        ? '通过后工作流从审核节点继续执行；意见记入审计日志。'
        : '画了驳回分支的走驳回分支；没画的流程终止、运行记为已取消，意见写进运行的错误原因。意见同时记入审计日志。'}
      onClose={() => { if (!submitting) onCancel() }}
      footer={
        <>
          <Button variant="ghost" size="md" disabled={submitting} onClick={onCancel}>取消</Button>
          <Button variant={approved ? 'primary' : 'danger'} size="md" disabled={submitting} onClick={() => onSubmit(comment)}>
            {submitting ? '提交中…' : approved ? '确认通过' : '确认驳回'}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-1.5">
        <label htmlFor="review-comment" className="text-[13px] font-medium">审批意见</label>
        <Textarea
          id="review-comment"
          rows={4}
          value={comment}
          maxLength={COMMENT_MAX_LENGTH}
          onChange={(e) => setComment(e.target.value)}
          placeholder={approved ? '选填，如：数据核对无误' : '建议写明驳回原因，提交人能在运行记录里看到'}
          className="resize-y text-[13px]"
        />
        <span className="self-end text-[12px] text-muted-foreground">{comment.length}/{COMMENT_MAX_LENGTH}</span>
      </div>
    </Modal>
  )
}

export default function ReviewDialog(props: Props) {
  if (!props.target) return null
  // 换一条运行或换一种结论时按 key 重建，上一次没提交的意见不会串到下一次
  return <ReviewForm key={`${props.target.run.id}-${props.target.decision}`} {...props} target={props.target} />
}
