import { Check, ChevronDown, Sparkles } from 'lucide-react'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '../shadcn/dropdown-menu'

// 思考强度：输入坞左下角的一个小胶囊，三档语义映射到后端的 thinking 开关
// （快速 = disabled，跟随 = 不传，深度 = enabled）。选择只作用于本次对话，优先级高于智能体 / 模型的配置。
// 深度档带流光：外圈用 accent 色的低透明度扫光 + 柔和光晕，深色主题下同样成立（全部走 token）。
export type ThinkingEffort = 'auto' | 'fast' | 'deep'

const OPTIONS: { value: ThinkingEffort; label: string; hint: string }[] = [
  { value: 'auto', label: '跟随配置', hint: '用智能体 / 模型里保存的思考设置' },
  { value: 'fast', label: '快速', hint: '关闭思考，首字更快' },
  { value: 'deep', label: '深度', hint: '开启思考，回答更完整' },
]

interface Props {
  value: ThinkingEffort
  onChange: (value: ThinkingEffort) => void
  disabled?: boolean
}

export default function ThinkingEffortPicker({ value, onChange, disabled }: Props) {
  const current = OPTIONS.find((o) => o.value === value) ?? OPTIONS[0]
  return (
    <DropdownMenu modal={false}>
      <DropdownMenuTrigger asChild>
        <button
          type="button"
          disabled={disabled}
          aria-label={`思考强度：${current.label}`}
          // 底色 / 边框 / 文字色写在 styles.css 的 .effort-pill 里：移动端要换成实底胶囊，行内样式压不住
          className={`effort-pill inline-flex h-7 items-center gap-1 rounded-full px-2.5 text-[12px] transition-colors disabled:opacity-50 ${value === 'deep' ? 'effort-pill--deep' : ''}`}
        >
          <Sparkles className="size-3" aria-hidden="true" />
          <span>思考 · {current.label}</span>
          <ChevronDown className="size-3 opacity-60" aria-hidden="true" />
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" side="top" className="w-52 text-[12.5px]">
        {OPTIONS.map((o) => (
          <DropdownMenuItem key={o.value} onSelect={() => onChange(o.value)} className="flex items-start gap-2">
            <span className="mt-0.5 w-3.5 shrink-0">{o.value === value ? <Check className="size-3.5" /> : null}</span>
            <span className="min-w-0 flex-1">
              <span className="block">{o.label}</span>
              <span className="block text-[11.5px] text-muted-foreground">{o.hint}</span>
            </span>
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
