import { useEffect, useState, type CSSProperties } from 'react'
import { Search, X } from 'lucide-react'
import { Input } from '@/components/shadcn/input'

// 服务端搜索框：300ms 防抖后才把 q 交给筛选条件，避免每敲一个字发一次请求。
// 手机上字号 16px：低于 16px 时 iOS Safari 聚焦输入框会整页放大（docs/07 第 11 节），桌面保持 13px。
interface Props {
  value?: string
  onChange: (value?: string) => void
  placeholder?: string
  width?: number
  /** 撑满容器、不设宽度上限（手机导航抽屉里的会话搜索） */
  block?: boolean
  /** md：40px 高、圆角更大，给触屏为主的场景；默认 sm 是 32px 的筛选条尺寸 */
  size?: 'sm' | 'md'
}

export default function SearchInput({ value, onChange, placeholder = '搜索名称', width = 220, block, size = 'sm' }: Props) {
  const [text, setText] = useState(value ?? '')
  useEffect(() => { setText(value ?? '') }, [value])
  useEffect(() => {
    const handle = setTimeout(() => { if ((text || undefined) !== (value || undefined)) onChange(text || undefined) }, 300)
    return () => clearTimeout(handle)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [text])

  // 宽度用 maxWidth 而不是 width：窄屏的筛选条把它压成半宽两列时，固定 width 会溢出
  // （内联 width 的优先级高于任何 class，CSS 里的 flex-basis 压不住它）。
  // 上限经 CSS 变量交给 styles.css 的 .search-input 落地，不直接写行内 maxWidth：
  // 手机筛选条里要放开上限、让搜索框吃满所在行（.filter-bar-fields .search-input），行内样式同样压不住
  return (
    <div className="search-input relative" style={{ '--search-input-max': block ? 'none' : `${width}px`, flex: '1 1 auto', minWidth: 0 } as CSSProperties}>
      <Search className={`pointer-events-none absolute top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground ${size === 'md' ? 'left-3' : 'left-2.5'}`} />
      <Input
        value={text}
        onChange={(e) => setText(e.target.value)}
        placeholder={placeholder}
        aria-label={placeholder}
        className={size === 'md'
          ? 'h-10 rounded-xl pr-9 pl-9 text-[16px] md:text-[14px]'
          : 'h-8 pr-7 pl-8 text-[16px] md:text-[13px]'}
      />
      {text && (
        <button
          type="button"
          aria-label="清空"
          onClick={() => setText('')}
          className={`absolute top-1/2 -translate-y-1/2 rounded text-muted-foreground hover:bg-accent ${size === 'md' ? 'right-1 p-2.5' : 'right-1.5 p-0.5'}`}
        >
          <X className="size-3.5" />
        </button>
      )}
    </div>
  )
}
