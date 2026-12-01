import { useState } from 'react'
import { Check, ChevronDown, Search } from 'lucide-react'
import { Checkbox } from '@/components/shadcn/checkbox'
import { Input } from '@/components/shadcn/input'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/shadcn/popover'
import type { RemoteSearch } from '../../../hooks/useOptionSearch'

// 装配页的单选 / 多选下拉。从 ConfigSections 拆出（2026-11-29，该文件近 300 行），并加上服务端搜索：
// search.remote 为真（选项总数超过一页）时，输入交给 search.onSearch 去服务端按名称搜，不再本地过滤；
// 关闭下拉时清空关键字、列表回到第一页。已选中的项由调用方保证始终在 options 里（不然触发器上只剩一个数字）。

export interface Option { value: number; label: string; disabled?: boolean }

// 下拉触发器的统一样式：与 shadcn SelectTrigger 视觉一致
const TRIGGER = 'flex h-9 w-full items-center justify-between gap-2 rounded-md border border-border-strong bg-transparent px-3 text-[13.5px] text-foreground outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 aria-invalid:border-destructive'

// 搜索框与关键字：本地模式自己过滤，远端模式把输入交给 onSearch
function useKeyword(options: Option[], search?: RemoteSearch) {
  const [keyword, setKeyword] = useState('')
  const remote = !!search?.remote
  const k = keyword.trim().toLowerCase()
  const shown = remote || !k ? options : options.filter((o) => o.label.toLowerCase().includes(k))
  const type = (v: string) => { setKeyword(v); if (remote) search?.onSearch(v) }
  const reset = () => { if (keyword) { setKeyword(''); if (remote) search?.onSearch('') } }
  return { keyword, shown, type, reset, remote }
}

function SearchBox({ value, onChange, remote }: { value: string; onChange: (v: string) => void; remote: boolean }) {
  return (
    <div className="relative mb-1">
      <Search className="pointer-events-none absolute left-2 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
      <Input autoFocus value={value} onChange={(e) => onChange(e.target.value)} placeholder={remote ? '超过 100 个，输入名称搜索' : '搜索'} className="h-8 pl-7 text-[13px]" />
    </div>
  )
}

// 单选：Radix 没有内置搜索，这里用 Popover + 过滤框自绘（模型可能有几十个）
export function SingleSelect({ value, onChange, options, placeholder, searchable, search, invalid, emptyText = '没有可选项' }: {
  value?: number
  onChange: (v: number) => void
  options: Option[]
  placeholder: string
  searchable?: boolean
  search?: RemoteSearch
  invalid?: boolean
  emptyText?: string
}) {
  const [open, setOpen] = useState(false)
  // 没有搜索框时关键字恒为空，kw.shown 就是全部选项
  const kw = useKeyword(options, search)
  const selected = options.find((o) => o.value === value)
  const shown = kw.shown
  return (
    <Popover open={open} onOpenChange={(next) => { setOpen(next); if (!next) kw.reset() }}>
      <PopoverTrigger asChild>
        <button type="button" className={TRIGGER} aria-label={placeholder} aria-invalid={invalid}>
          <span className={`truncate ${selected ? '' : 'text-muted-foreground'}`}>{selected?.label ?? placeholder}</span>
          <ChevronDown className="size-4 shrink-0 text-muted-foreground" />
        </button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-[300px] p-1.5">
        {(searchable || kw.remote) && <SearchBox value={kw.keyword} onChange={kw.type} remote={kw.remote} />}
        <div className="max-h-[260px] overflow-auto">
          {shown.length === 0 && <p className="m-0 px-2 py-1.5 text-[12.5px] text-muted-foreground">{emptyText}</p>}
          {shown.map((o) => (
            <button
              key={o.value}
              type="button"
              disabled={o.disabled}
              onClick={() => { onChange(o.value); setOpen(false) }}
              className="flex w-full items-center justify-between gap-2 rounded px-2 py-1.5 text-left text-[13.5px] hover:bg-accent disabled:cursor-not-allowed disabled:opacity-50"
            >
              <span className="truncate">{o.label}</span>
              {o.value === value && <Check className="size-3.5 shrink-0 text-primary" />}
            </button>
          ))}
        </div>
      </PopoverContent>
    </Popover>
  )
}

// 多选：Radix 没有多选，用 Popover + Checkbox 列表；触发器显示已选名称（超过两个折叠成"已选 N 个"）
export function MultiSelect({ value = [], onChange, options, placeholder, search, invalid }: {
  value?: number[]
  onChange: (v: number[]) => void
  options: Option[]
  placeholder: string
  search?: RemoteSearch
  invalid?: boolean
}) {
  const [open, setOpen] = useState(false)
  const kw = useKeyword(options, search)
  const selected = options.filter((o) => value.includes(o.value))
  const text = selected.length === 0
    ? placeholder
    : selected.length <= 2 ? selected.map((o) => o.label).join('、') : `已选 ${selected.length} 个`
  const toggle = (id: number) => onChange(value.includes(id) ? value.filter((v) => v !== id) : [...value, id])
  return (
    <Popover open={open} onOpenChange={(next) => { setOpen(next); if (!next) kw.reset() }}>
      <PopoverTrigger asChild>
        <button type="button" className={TRIGGER} aria-label={placeholder} aria-invalid={invalid}>
          <span className={`truncate ${selected.length ? '' : 'text-muted-foreground'}`}>{text}</span>
          <ChevronDown className="size-4 shrink-0 text-muted-foreground" />
        </button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-[320px] p-1.5">
        {kw.remote && <SearchBox value={kw.keyword} onChange={kw.type} remote />}
        <div className="max-h-[280px] overflow-auto">
          {kw.shown.length === 0 && <p className="m-0 px-2 py-1.5 text-[12.5px] text-muted-foreground">没有可选项</p>}
          {kw.shown.map((o) => (
            <label key={o.value} className="flex cursor-pointer items-center gap-2 rounded px-2 py-1.5 text-[13.5px] hover:bg-accent">
              <Checkbox checked={value.includes(o.value)} onCheckedChange={() => toggle(o.value)} />
              <span className="truncate">{o.label}</span>
            </label>
          ))}
        </div>
      </PopoverContent>
    </Popover>
  )
}
