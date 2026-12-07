import { useState } from 'react'
import { Pencil, Trash2 } from 'lucide-react'
import { cn } from 'cn'
import { Checkbox } from '@/components/shadcn/checkbox'
import type { ChunkRow } from '../../api'
import StatusTag from '../common/StatusTag'
import EnableSwitch from '../common/EnableSwitch'
import TimeCell from '../common/TimeCell'
import Badge from '../ui/Badge'
import Button from '../ui/Button'
import InlineConfirm from '../ui/InlineConfirm'
import { locationText, type HitLocation } from '../trace/HitCard'

// 切片列表：非表格（长文本列表），自己渲染行 + 翻页；勾选只作用于当前页。
// 每行显示定位（解析序号 / 页码 / 表格行）、来源、启停、字数与 token、最后修改人与时间，正文默认折叠 4 行。
interface Props {
  items: ChunkRow[]
  offset: number
  selectedKeys: number[]
  onSelectionChange: (keys: number[]) => void
  /** 文档处理中：写操作全部禁用（后端 400） */
  readOnly: boolean
  onToggleEnabled: (chunk: ChunkRow) => Promise<unknown>
  onEdit: (chunk: ChunkRow) => void
  onDelete: (chunk: ChunkRow) => void
}

// 折叠时正文露出的行数
const CLAMP = 4

// 解析产物的定位：meta.index 是分片序号（0 起），页码 / 表格行等由解析器写入
function locationOf(c: ChunkRow): { rank: string; where: string } {
  const meta = (c.meta ?? {}) as Record<string, unknown> & HitLocation
  const index = typeof meta.index === 'number' ? meta.index + 1 : null
  return { rank: index ? `#${index}` : '', where: locationText(meta) }
}

export default function ChunkList({ items, offset, selectedKeys, onSelectionChange, readOnly, onToggleEnabled, onEdit, onDelete }: Props) {
  const [expanded, setExpanded] = useState<number[]>([])
  const toggle = (id: number) => setExpanded((ids) => (ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id]))
  const select = (id: number, on: boolean) => onSelectionChange(on ? [...selectedKeys, id] : selectedKeys.filter((k) => k !== id))
  // 勾选只作用于当前页：全选 / 取消全选都按本页 items 算
  const pageIds = items.map((c) => c.id)
  const allSelected = pageIds.length > 0 && pageIds.every((id) => selectedKeys.includes(id))
  const toggleAll = () => onSelectionChange(allSelected
    ? selectedKeys.filter((k) => !pageIds.includes(k))
    : Array.from(new Set([...selectedKeys, ...pageIds])))

  return (
    <div className="flex flex-col">
      <div className="flex items-center gap-2 border-b border-border pb-2">
        <Checkbox checked={allSelected} disabled={readOnly} onCheckedChange={toggleAll} aria-label="全选本页" />
        <span className="text-[12.5px] text-muted-foreground">全选本页（{pageIds.length} 条）</span>
      </div>
      <ul className="m-0 flex list-none flex-col p-0">
        {items.map((c, idx) => {
          const open = expanded.includes(c.id)
          const long = c.content.split('\n').length > CLAMP || c.content.length > 320
          const { rank, where } = locationOf(c)
          return (
            <li key={c.id} className="flex items-start gap-2.5 border-b border-border py-3 first:pt-0 last:border-b-0">
              <span className="pt-0.5">
                <Checkbox checked={selectedKeys.includes(c.id)} disabled={readOnly} onCheckedChange={(v) => select(c.id, v === true)} aria-label="选择该切片" />
              </span>
              <div className="flex min-w-0 flex-1 flex-col gap-1.5">
                <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                  <span className="text-[13px] font-semibold">{rank || `#${offset + idx + 1}`}</span>
                  {where && <span className="text-[12px] text-muted-foreground">{where}</span>}
                  <StatusTag domain="chunkSource" value={c.source} />
                  {!c.is_enabled && <Badge tone="neutral">已停用</Badge>}
                  <span className="text-[12px] text-muted-foreground">{c.content.length.toLocaleString()} 字 · {(c.token_count ?? 0).toLocaleString()} tokens</span>
                  <span className="ml-auto text-[12px] text-muted-foreground">
                    {c.updated_by_username ?? '系统'} · <TimeCell value={c.updated_at ?? c.created_at} />
                  </span>
                </div>
                <p className={cn('m-0 whitespace-pre-wrap text-[13px] leading-relaxed text-foreground', !open && 'line-clamp-4')}>{c.content}</p>
                <div className="flex flex-wrap items-center gap-1">
                  {long && <Button size="sm" variant="ghost" onClick={() => toggle(c.id)}>{open ? '收起' : '展开'}</Button>}
                  <Button size="sm" variant="ghost" icon={<Pencil className="size-3.5" />} disabled={readOnly} onClick={() => onEdit(c)}>编辑</Button>
                  <InlineConfirm message="删除这条切片？删除后无法恢复" danger onConfirm={() => { if (!readOnly) onDelete(c) }}>
                    <Button size="sm" variant="danger" icon={<Trash2 className="size-3.5" />} disabled={readOnly}>删除</Button>
                  </InlineConfirm>
                </div>
              </div>
              <span className="pt-0.5">
                <EnableSwitch checked={c.is_enabled} disabled={readOnly} onToggle={() => onToggleEnabled(c)} />
              </span>
            </li>
          )
        })}
      </ul>
    </div>
  )
}
