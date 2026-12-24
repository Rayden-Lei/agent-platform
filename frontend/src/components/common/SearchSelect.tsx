import { useState } from 'react'
import { ChevronDown } from 'lucide-react'
import { Input } from '@/components/shadcn/input'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/shadcn/popover'
import FilterTrigger from './FilterTrigger'

// 可搜索单选（筛选条用）：智能体 / 工作流可能有上百条，shadcn Select 没有内置搜索，这里用 Popover + 输入框自己拼一个。
// error 是选项加载失败的文案：必须显示出来，否则下拉里只有"没有匹配项"，
// 用户分不清"系统里一个都没有"还是"列表没取到"（与 Schedules 页工作流下拉同一口径）
export interface SearchSelectOption { value: string; label: string }

interface Props {
  value?: string
  onChange: (v?: string) => void
  placeholder: string
  options: SearchSelectOption[]
  width: number
  error?: string | null
}

export default function SearchSelect({ value, onChange, placeholder, options, width, error }: Props) {
  const [open, setOpen] = useState(false)
  const [q, setQ] = useState('')
  const current = options.find((o) => o.value === value)
  const keyword = q.trim().toLowerCase()
  const shown = keyword ? options.filter((o) => o.label.toLowerCase().includes(keyword)) : options
  const pick = (v?: string) => { onChange(v); setOpen(false); setQ('') }

  return (
    <Popover open={open} onOpenChange={(next) => { setOpen(next); if (!next) setQ('') }}>
      <PopoverTrigger asChild>
        <FilterTrigger style={{ width }} muted={!current} aria-label={placeholder} suffix={<ChevronDown className="size-3.5 opacity-60" />}>
          {current?.label ?? placeholder}
        </FilterTrigger>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-[240px] p-2">
        <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="搜索名称" className="h-8 text-[13px]" />
        {/* 限高 + flex-col 时子项默认 flex-shrink:1，会被压扁（15 项从 32px 压到 16px、文字被裁掉）；
            列表要么滚要么整项显示，所以子项一律 shrink-0 */}
        <div className="mt-1.5 flex max-h-[260px] flex-col gap-0.5 overflow-y-auto [&>*]:shrink-0">
          <button
            type="button"
            onClick={() => pick(undefined)}
            className="rounded-md px-2 py-1.5 text-left text-[13px] text-muted-foreground hover:bg-accent hover:text-foreground"
          >
            全部{placeholder}
          </button>
          {error && <span className="px-2 py-2 text-center text-[12.5px] text-destructive">{error}</span>}
          {!error && shown.length === 0 && <span className="px-2 py-3 text-center text-[12.5px] text-muted-foreground">没有匹配项</span>}
          {shown.map((o) => (
            <button
              key={o.value}
              type="button"
              onClick={() => pick(o.value)}
              className={`truncate rounded-md px-2 py-1.5 text-left text-[13px] hover:bg-accent hover:text-foreground ${o.value === value ? 'bg-accent text-foreground' : 'text-foreground'}`}
            >
              {o.label}
            </button>
          ))}
        </div>
      </PopoverContent>
    </Popover>
  )
}
