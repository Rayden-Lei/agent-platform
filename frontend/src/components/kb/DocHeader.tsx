import { ArrowLeft, Download } from 'lucide-react'
import type { DocumentRow } from '../../api'
import PageHeader from '../layout/PageHeader'
import StatusTag from '../common/StatusTag'
import EnableSwitch from '../common/EnableSwitch'
import Button from '../ui/Button'

// 文档二级页的页头：面包屑「知识库 → 库名 → 文档名」、标题、状态标签，以及切片数、类型、文档启停、下载原文件。
// 纯展示，数据与回调由页面注入（下载状态、启停请求都在页面里）。
interface Props {
  kbId: number
  kbName?: string | null
  doc: DocumentRow | null
  documentId: number
  downloading: boolean
  /** 文档处理中（不是 ready / failed）：启停与切片写操作全部禁用并提示原因（决策 3） */
  readOnly: boolean
  onDownload: () => void
  onToggleEnabled: () => Promise<unknown>
  onBack: () => void
}

export default function DocHeader({ kbId, kbName, doc, documentId, downloading, readOnly, onDownload, onToggleEnabled, onBack }: Props) {
  // chunk_count 只算解析产物（处理进度按它算），人工新增的单独展示
  const total = doc ? doc.chunk_count + doc.manual_chunk_count : 0
  return (
    <div className="flex flex-col gap-3">
      <PageHeader
        crumbs={[
          { label: '知识库', to: '/knowledge-bases' },
          { label: kbName ?? `#${kbId}`, to: `/knowledge-bases/${kbId}` },
          { label: doc?.name ?? `#${documentId}` },
        ]}
        title={doc?.name ?? ''}
        tags={doc && (
          <span className="inline-flex flex-wrap items-center gap-1.5">
            <StatusTag domain="document" value={doc.status} />
            {!doc.is_enabled && <StatusTag domain="enabled" value={false} />}
          </span>
        )}
        extra={
          <span className="inline-flex flex-wrap items-center gap-2">
            <Button variant="secondary" size="md" icon={<Download />} disabled={!doc || downloading} onClick={onDownload}>
              {downloading ? '下载中…' : '下载原文件'}
            </Button>
            <Button variant="secondary" size="md" icon={<ArrowLeft />} onClick={onBack}>返回</Button>
          </span>
        }
      />
      {doc && (
        <dl className="m-0 grid grid-cols-1 gap-x-5 gap-y-2 sm:grid-cols-2 md:grid-cols-4">
          <div className="min-w-0">
            <dt className="text-[12px] text-muted-foreground">切片</dt>
            <dd className="m-0 text-[13.5px] text-foreground">切片 {total.toLocaleString()}（人工 {doc.manual_chunk_count.toLocaleString()}）</dd>
          </div>
          <div className="min-w-0">
            <dt className="text-[12px] text-muted-foreground">类型</dt>
            <dd className="m-0 text-[13.5px] text-foreground">{doc.file_type.toUpperCase()}</dd>
          </div>
          <div className="min-w-0">
            <dt className="text-[12px] text-muted-foreground">文档启停</dt>
            <dd className="m-0 flex flex-wrap items-center gap-2 text-[13.5px] text-foreground">
              <EnableSwitch checked={doc.is_enabled} disabled={readOnly} onToggle={onToggleEnabled} />
              <span className="text-[12px] text-muted-foreground">停用后该文档的切片不参与检索</span>
            </dd>
          </div>
        </dl>
      )}
    </div>
  )
}
