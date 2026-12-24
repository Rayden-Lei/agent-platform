import { useState } from 'react'
import { RefreshCw } from 'lucide-react'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/shadcn/select'
import { listAgentFeedbacks, type AgentFeedbackRow } from '../../api'
import { FEEDBACK_REASON_LABELS } from '../../constants/feedback'
import { usePagedList } from '../../hooks/usePagedList'
import Badge from '../ui/Badge'
import Button from '../ui/Button'
import ContentHidden from '../common/ContentHidden'
import EmptyState from '../common/EmptyState'
import TimeCell from '../common/TimeCell'
import DataTable, { type DataColumn } from '../table/DataTable'

// 智能体详情的"用户反馈"页签（docs/15 CH-09）：分页表格 + 赞 / 踩筛选。
// reason 代码映射成中文在 constants/feedback.ts，与后端白名单一一对应，避免两边各写一份。
interface Props { agentId: number }

const ALL = 'all'

export default function AgentFeedbackTab({ agentId }: Props) {
  const [rating, setRating] = useState<string>(ALL)
  const list = usePagedList<AgentFeedbackRow>(listAgentFeedbacks.bind(null, agentId), {
    filters: { rating: rating === ALL ? undefined : rating }, pageSize: 10,
  })

  // 看不了对话原文时（docs/15 D-14）去掉回答摘要与补充说明两列，不摆两列横杠；同一个智能体的各行一致
  const hidden = list.items.some((r) => r.content_hidden)

  const columns: DataColumn<AgentFeedbackRow>[] = ([
    {
      key: 'rating', header: '评价', width: 80,
      cell: (r) => <Badge tone={r.rating === 'like' ? 'success' : 'danger'}>{r.rating === 'like' ? '赞' : '踩'}</Badge>,
    },
    {
      key: 'answer_excerpt', header: '回答摘要', primary: true, minWidth: 260,
      cell: (r) => <span title={r.answer_excerpt || undefined}>{r.answer_excerpt || '-'}</span>,
    },
    {
      key: 'reasons', header: '原因', width: hidden ? undefined : 160, primary: hidden, hideOnMobile: !hidden,
      cell: (r) => <span className="text-[13px] text-muted-foreground">{r.reasons.length ? r.reasons.map((x) => FEEDBACK_REASON_LABELS[x] ?? x).join('、') : '-'}</span>,
    },
    {
      key: 'comment', header: '补充说明', hideOnMobile: true,
      cell: (r) => <span className="text-muted-foreground" title={r.comment || undefined}>{r.comment || '-'}</span>,
    },
    { key: 'rater', header: '评价人', width: 150, cell: (r) => <span className="text-[13px]">{r.rater}</span> },
    { key: 'created_at', header: '评价时间', width: 170, cell: (r) => <TimeCell value={r.created_at} /> },
  ] as DataColumn<AgentFeedbackRow>[]).filter((c) => !hidden || (c.key !== 'answer_excerpt' && c.key !== 'comment'))

  return (
    <div className="flex flex-col gap-3">
      <div className="flex items-center gap-2">
        <Select value={rating} onValueChange={setRating}>
          <SelectTrigger size="sm" className="h-8 w-[120px] text-[13px]" aria-label="评价类型">
            <SelectValue placeholder="评价类型" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>全部评价</SelectItem>
            <SelectItem value="like">赞</SelectItem>
            <SelectItem value="dislike">踩</SelectItem>
          </SelectContent>
        </Select>
        <Button variant="secondary" size="sm" onClick={list.reload} disabled={list.loading}>
          <RefreshCw className="size-3.5" />刷新
        </Button>
      </div>
      {hidden && <ContentHidden />}
      <DataTable
        columns={columns}
        rows={list.items}
        rowKey={(r) => r.id}
        loading={list.loading}
        error={list.error}
        empty={<EmptyState description="还没有用户反馈" />}
        onRetry={list.reload}
        page={list.page}
        pageSize={list.pageSize}
        total={list.total}
        onPageChange={list.load}
      />
    </div>
  )
}
