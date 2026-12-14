import { useState } from 'react'
import { Check, ChevronDown, Search } from 'lucide-react'
import { Input } from '@/components/shadcn/input'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/shadcn/popover'

// 智能体 / 模型选择器：shadcn Select 不带搜索，而这里有几十个选项（>100 时还要远端搜），
// 所以用 Popover + 输入框自绘；remoteSearch 为真时把输入交给页面去请求。
// variant='inline' 是输入坞里的胶囊形态（桌面细边框、手机实底，样式在 styles.css 的 .picker-inline），不占满整行。
interface Option { value: number; label: string }

// 超过这么多条才显示搜索框：两三个选项一眼就能看完，搜索框只是多一层；手机上它的 autoFocus 还会把键盘顶起来盖住列表。
// 8 条以内正好放进下面 280px 的列表高度、不用滚动。远端搜索模式下手头的列表可能只是第一页，始终显示。
const SEARCH_THRESHOLD = 8

interface Props {
  value: number | null
  options: Option[]
  remoteSearch?: boolean
  onSearch?: (q: string) => void
  onChange: (id: number) => void
  emptyText?: string
  placeholder?: string
  variant?: 'default' | 'inline'
}

export default function AgentPicker({ value, options, remoteSearch, onSearch, onChange, emptyText = '没有可选项', placeholder = '选择已发布的智能体', variant = 'default' }: Props) {
  const [open, setOpen] = useState(false)
  const [keyword, setKeyword] = useState('')
  const selected = options.find((o) => o.value === value)
  const showSearch = remoteSearch || options.length > SEARCH_THRESHOLD
  // 本地模式自己过滤；远端模式已经把结果收窄了，不再二次过滤
  const shown = remoteSearch ? options : options.filter((o) => o.label.toLowerCase().includes(keyword.trim().toLowerCase()))

  const type = (v: string) => {
    setKeyword(v)
    if (remoteSearch) onSearch?.(v)
  }

  return (
    <Popover open={open} onOpenChange={(next) => { setOpen(next); if (!next) { setKeyword(''); if (remoteSearch) onSearch?.('') } }}>
      <PopoverTrigger asChild>
        {variant === 'inline' ? (
          <button
            type="button"
            aria-label={placeholder}
            // 边框与文字色写在 styles.css 的 .picker-inline 里：移动端输入坞要换成实底胶囊，行内样式压不住
            className="picker-inline inline-flex h-7 min-w-0 max-w-[190px] items-center gap-1 rounded-full px-2.5 text-[12px] transition-colors"
          >
            <span className="truncate">{selected?.label ?? placeholder}</span>
            <ChevronDown className="size-3 shrink-0 opacity-60" />
          </button>
        ) : (
          <button
            type="button"
            aria-label={placeholder}
            className="flex h-9 w-full items-center justify-between gap-2 rounded-md border border-border-strong bg-transparent px-3 text-[13.5px] text-foreground outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50"
          >
            <span className={`truncate ${selected ? '' : 'text-muted-foreground'}`}>{selected?.label ?? placeholder}</span>
            <ChevronDown className="size-4 shrink-0 text-muted-foreground" />
          </button>
        )}
      </PopoverTrigger>
      <PopoverContent
        align="start"
        side={variant === 'inline' ? 'top' : 'bottom'}
        // 胶囊形态按内容收宽：选项通常是几个短名字，固定 260px 在手机上快占满半屏，弹出来一大块空白；
        // 下拉框形态跟随整行输入框，保留固定宽度
        className={variant === 'inline' ? 'w-max min-w-40 max-w-[min(260px,calc(100vw-24px))] p-1' : 'w-[260px] p-1.5'}
      >
        {showSearch && (
          <div className="relative mb-1">
            <Search className="pointer-events-none absolute left-2 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
            <Input autoFocus value={keyword} onChange={(e) => type(e.target.value)} placeholder={placeholder} className="h-8 pl-7 text-[13px]" />
          </div>
        )}
        <div className="max-h-[280px] overflow-auto">
          {shown.length === 0 && <p className="m-0 px-2 py-1.5 text-[12.5px] text-muted-foreground">{emptyText}</p>}
          {shown.map((o) => (
            <button
              key={o.value}
              type="button"
              onClick={() => { onChange(o.value); setOpen(false) }}
              // 触屏下每行撑到 44px 高（docs/07 第 11 节），鼠标设备保持紧凑
              className="flex w-full items-center justify-between gap-2 rounded px-2 py-1.5 text-left text-[13.5px] hover:bg-accent [@media(pointer:coarse)]:min-h-11"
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
