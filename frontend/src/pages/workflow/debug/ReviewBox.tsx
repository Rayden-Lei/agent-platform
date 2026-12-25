import { useState } from 'react'
import { Check, X } from 'lucide-react'
import { Textarea } from '@/components/shadcn/textarea'
import JsonView from '../../../components/common/JsonView'
import Notice from '../../../components/common/Notice'
import Button from '../../../components/ui/Button'

// 试运行停在人工审核节点：直接在编辑器里通过或驳回，接着往下跑（只有发起人能批，发起 30 分钟内有效）。
interface Props { interrupt: unknown; busy: boolean; onReview: (decision: 'approved' | 'rejected', comment: string) => Promise<boolean> }

export default function ReviewBox({ interrupt, busy, onReview }: Props) {
  const [comment, setComment] = useState('')
  const info = (interrupt ?? {}) as { instruction?: string; data?: unknown }
  return (
    <div className="flex flex-col gap-2">
      <Notice title="停在人工审核">{info.instruction}</Notice>
      <JsonView title="待审核的内容" value={info.data} maxHeight={140} />
      <Textarea value={comment} rows={2} maxLength={1000} onChange={(e) => setComment(e.target.value)} aria-label="审批意见" placeholder="审批意见（选填）" className="resize-y text-[12.5px]" />
      <div className="grid grid-cols-2 gap-2">
        <Button variant="primary" size="md" icon={<Check />} disabled={busy} onClick={() => void onReview('approved', comment)}>通过</Button>
        <Button variant="danger" size="md" icon={<X />} disabled={busy} onClick={() => void onReview('rejected', comment)}>驳回</Button>
      </div>
    </div>
  )
}
