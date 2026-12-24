import type { KbRebuildStatus } from '../../api'
import Notice from '../common/Notice'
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
  const toggle = <Button variant="secondary" onClick={() => onFilter(!filtering)}>{filtering ? '看全部文档' : '只看这些文档'}</Button>
  if (!status.stale_documents) return <Notice className="shrink-0" tone="success" title="没有需要重建的文档了" action={toggle} />
  return (
    <Notice
      className="shrink-0"
      title={`${status.stale_documents.toLocaleString()} 篇文档的 ${status.stale_chunks.toLocaleString()} 个切片需要重建`}
      action={toggle}
    >
      <ul className="m-0 list-none p-0">
        {REASONS.filter((r) => status.by_reason[r.key] > 0).map((r) => <li key={r.key}>{status.by_reason[r.key].toLocaleString()} 个{r.label}</li>)}
      </ul>
      {filtering ? '下面只列了这些文档：勾选后点「批量重新解析」，会清掉旧切片并按当前向量模型重新入库。' : '重新解析这些文档即可重建。'}
    </Notice>
  )
}
