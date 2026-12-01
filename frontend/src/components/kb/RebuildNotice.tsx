import { TriangleAlert } from 'lucide-react'
import type { KbRebuildStatus } from '../../api'
import Button from '../ui/Button'

// 文档页签顶部的"有切片需要重建"提示（docs/09 第 4 节「降级前入库的切片无法批量重建」）。
// 只在有需要重建的切片时出现；点「只看这些文档」切到 needs_rebuild 筛选，勾选后用现有的「批量重新解析」重建。
// 没有新增"一键重建全部"：重新解析会清掉切片重来，几篇大表格一起排队要跑很久，让人看清是哪几篇再动手。
interface Props {
  status: KbRebuildStatus | null
  filtering: boolean
  onFilter: (on: boolean) => void
}

const REASONS: { key: keyof KbRebuildStatus['by_reason']; label: string }[] = [
  { key: 'degraded', label: '入库时向量服务失败、降级成了 hash 向量（语义检索查不准）' },
  { key: 'other_dim', label: '不是按当前向量模型的维度入库的（检索时被排除）' },
  { key: 'other_model', label: '入库时用的模型与当前绑定的不同（检索结果是噪声）' },
]

export default function RebuildNotice({ status, filtering, onFilter }: Props) {
  if (!status || (!status.stale_documents && !filtering)) return null
  if (filtering && !status.stale_documents) {
    return (
      <div className="flex shrink-0 items-center justify-between gap-2 rounded-lg border border-border bg-secondary/50 px-3 py-2 text-[12.5px]">
        <span className="text-muted-foreground">没有需要重建的文档了</span>
        <Button size="sm" variant="secondary" onClick={() => onFilter(false)}>看全部文档</Button>
      </div>
    )
  }
  const reasons = REASONS.filter((r) => status.by_reason[r.key] > 0)
  return (
    <div className="flex shrink-0 items-start gap-2 rounded-lg border border-[rgba(217,119,6,.35)] bg-[rgba(217,119,6,.08)] px-3 py-2 text-[12.5px]">
      <TriangleAlert className="mt-0.5 size-3.5 shrink-0 text-[#B45309]" />
      <div className="min-w-0 flex-1">
        <div className="font-medium text-foreground">
          {status.stale_documents.toLocaleString()} 篇文档的 {status.stale_chunks.toLocaleString()} 个切片需要重建
        </div>
        <ul className="m-0 mt-0.5 list-none p-0 text-muted-foreground">
          {reasons.map((r) => <li key={r.key}>{status.by_reason[r.key].toLocaleString()} 个：{r.label}</li>)}
        </ul>
        <div className="mt-0.5 text-muted-foreground">
          {filtering ? '下面只列了这些文档：勾选后点「批量重新解析」，会清掉旧切片并按当前向量模型重新入库。' : '重建 = 重新解析这些文档。'}
        </div>
      </div>
      <Button size="sm" variant="secondary" className="shrink-0" onClick={() => onFilter(!filtering)}>
        {filtering ? '看全部文档' : '只看这些文档'}
      </Button>
    </div>
  )
}
