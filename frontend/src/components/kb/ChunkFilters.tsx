import { useEffect, useState } from 'react'
import { Search, X } from 'lucide-react'
import { Input } from '@/components/shadcn/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/shadcn/select'
import { statusOptions } from '../../constants/status'

// 切片筛选：正文关键词（300ms 防抖、最长 200 字，% _ 由服务端按字面量处理）、启用状态、来源。
// 值与 URL 同步由页面用 useQueryState 负责，这里只接收 filters / setFilters。
// 索引签名是为了满足 useQueryState 的 Record<string, string | undefined> 约束
export type ChunkFiltersValue = { q?: string; is_enabled?: string; source?: string } & Record<string, string | undefined>
interface Props {
  filters: ChunkFiltersValue
  onChange: (patch: Partial<ChunkFiltersValue>) => void
}

const MAX_Q = 200

export default function ChunkFilters({ filters, onChange }: Props) {
  const [text, setText] = useState(filters.q ?? '')
  useEffect(() => { setText(filters.q ?? '') }, [filters.q])
  // 防抖：敲字时只更新本地，停 300ms 才把关键词交给筛选条件（避免每敲一个字发一次请求）
  useEffect(() => {
    const handle = setTimeout(() => {
      if ((text || undefined) !== (filters.q || undefined)) onChange({ q: text || undefined })
    }, 300)
    return () => clearTimeout(handle)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [text])

  return (
    <>
      <div className="relative" style={{ maxWidth: 260, flex: '1 1 auto', minWidth: 0 }}>
        <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
        <Input
          value={text}
          maxLength={MAX_Q}
          onChange={(e) => setText(e.target.value)}
          placeholder="搜索切片正文"
          className="h-8 pr-7 pl-8 text-[13px]"
          aria-label="搜索切片正文"
        />
        {text && (
          <button
            type="button"
            aria-label="清空"
            onClick={() => setText('')}
            className="absolute right-1.5 top-1/2 -translate-y-1/2 rounded p-0.5 text-muted-foreground hover:bg-accent"
          >
            <X className="size-3.5" />
          </button>
        )}
      </div>
      <Select value={filters.is_enabled ?? 'all'} onValueChange={(v) => onChange({ is_enabled: v === 'all' ? undefined : v })}>
        <SelectTrigger size="sm" className="h-8 w-[110px] text-[13px]" aria-label="启用状态">
          <SelectValue placeholder="启用状态" />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value="all">全部状态</SelectItem>
          <SelectItem value="true">启用</SelectItem>
          <SelectItem value="false">停用</SelectItem>
        </SelectContent>
      </Select>
      <Select value={filters.source ?? 'all'} onValueChange={(v) => onChange({ source: v === 'all' ? undefined : v })}>
        <SelectTrigger size="sm" className="h-8 w-[100px] text-[13px]" aria-label="来源">
          <SelectValue placeholder="来源" />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value="all">全部来源</SelectItem>
          {statusOptions('chunkSource').map((o) => <SelectItem key={o.value} value={o.value}>{o.label}</SelectItem>)}
        </SelectContent>
      </Select>
    </>
  )
}
