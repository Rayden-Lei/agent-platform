import { FileSpreadsheet, FileText, LoaderCircle, TriangleAlert, X } from 'lucide-react'
import type { ChatAttachment } from '../../api'
import type { DraftAttachment } from './useAttachmentDraft'

// 文件标签：输入框里待发送的（上传中 / 失败 / 可移除）与消息上已发送的（只读）共用一种样子。
const SHEET_TYPES = new Set(['csv', 'xlsx'])

const chipClass = 'inline-flex h-8 min-w-0 max-w-full items-center gap-1.5 rounded-lg border px-2.5 text-[12.5px] leading-none'

function FileIcon({ type }: { type?: string }) {
  const Icon = type && SHEET_TYPES.has(type) ? FileSpreadsheet : FileText
  return <Icon className="size-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
}

// 文件太长只读了前面一部分：必须让使用者看见，否则"它怎么没提到第八章"会被当成回答错了
function readNote(info: ChatAttachment) {
  return info.truncated ? `只读取了前 ${info.char_count.toLocaleString()} 字` : `${info.char_count.toLocaleString()} 字`
}

export function DraftAttachmentChips({ items, onRemove }: { items: DraftAttachment[]; onRemove: (key: string) => void }) {
  if (!items.length) return null
  return (
    <ul className="m-0 mb-2 flex list-none flex-wrap gap-1.5 p-0" aria-label="待发送的文件">
      {items.map((it) => (
        <li key={it.key} className={`${chipClass} pr-1 ${it.status === 'error' ? 'border-destructive/40 bg-destructive/5' : 'border-border bg-secondary/60'}`}>
          {it.status === 'uploading' && <LoaderCircle className="size-3.5 shrink-0 animate-spin text-muted-foreground" aria-hidden="true" />}
          {it.status === 'error' && <TriangleAlert className="size-3.5 shrink-0 text-destructive" aria-hidden="true" />}
          {it.status === 'ready' && <FileIcon type={it.info?.file_type} />}
          <span className="max-w-[180px] truncate text-foreground" title={it.name}>{it.name}</span>
          <span className={`min-w-0 truncate text-[11.5px] ${it.status === 'error' ? 'text-destructive' : it.info?.truncated ? 'text-[color:var(--warning)]' : 'text-muted-foreground'}`} title={it.error}>
            {it.status === 'uploading' ? '正在读取…' : it.status === 'error' ? it.error : it.info && readNote(it.info)}
          </span>
          <button type="button" aria-label={`移除 ${it.name}`} onClick={() => onRemove(it.key)}
            className="inline-flex size-6 shrink-0 items-center justify-center rounded-md text-muted-foreground outline-none transition-colors hover:bg-accent hover:text-foreground focus-visible:ring-[3px] focus-visible:ring-ring/50">
            <X className="size-3.5" aria-hidden="true" />
          </button>
        </li>
      ))}
    </ul>
  )
}

export function MessageAttachments({ items }: { items?: ChatAttachment[] }) {
  if (!items?.length) return null
  return (
    <ul className="m-0 flex max-w-full list-none flex-wrap justify-end gap-1.5 p-0" aria-label="随消息发送的文件">
      {items.map((a) => (
        <li key={a.id} className={`${chipClass} border-border bg-card`} title={`${a.name}（${readNote(a)}）`}>
          <FileIcon type={a.file_type} />
          <span className="max-w-[220px] truncate text-foreground">{a.name}</span>
          {a.truncated && <span className="shrink-0 text-[11.5px] text-[color:var(--warning)]">未读全</span>}
        </li>
      ))}
    </ul>
  )
}
