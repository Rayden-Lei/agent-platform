import { useState } from 'react'
import { Braces } from 'lucide-react'
import { Input } from '@/components/shadcn/input'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/shadcn/popover'
import type { VarGroup } from './variables'

// 可以填变量引用的输入框（docs/15 WF-08）：右侧按钮打开变量列表点选，不用再手写节点编号；
// 填好后在下面用人话写出它指的是什么，指向已删除的节点时标红。

export interface RefContext {
  groups: VarGroup[]
  describe: (value: string | undefined) => { text: string; broken: boolean } | null
}

function VariableMenu({ groups, onPick, label }: { groups: VarGroup[]; onPick: (ref: string) => void; label: string }) {
  const [open, setOpen] = useState(false)
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <button
          type="button"
          aria-label={label}
          title={label}
          className="flex size-8 shrink-0 items-center justify-center rounded-md border border-border-strong text-muted-foreground transition-colors hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          <Braces className="size-3.5" />
        </button>
      </PopoverTrigger>
      <PopoverContent align="end" className="max-h-[320px] w-[260px] overflow-auto p-1.5">
        {!groups.length && (
          <p className="m-0 px-2 py-3 text-center text-[12.5px] leading-relaxed text-muted-foreground">
            还没有可以引用的变量。给开始节点声明输入变量，或先把上游节点连到这里。
          </p>
        )}
        {groups.map((g) => (
          <div key={g.key} className="mb-1 last:mb-0">
            <div className="truncate px-2 pb-0.5 pt-1.5 text-[11.5px] text-muted-foreground">{g.title}</div>
            {g.options.map((o) => (
              <button
                key={o.ref}
                type="button"
                onClick={() => { onPick(o.ref); setOpen(false) }}
                className="flex min-h-8 w-full items-center rounded-md px-2 py-1 text-left text-[12.5px] text-foreground hover:bg-accent focus-visible:bg-accent focus-visible:outline-none"
              >
                <span className="min-w-0 break-words">{o.label}</span>
              </button>
            ))}
          </div>
        ))}
      </PopoverContent>
    </Popover>
  )
}

export default function RefInput({ value, onChange, placeholder, refs, ariaLabel }: {
  value: string | undefined
  onChange: (value: string) => void
  placeholder?: string
  refs: RefContext
  ariaLabel: string
}) {
  const meaning = refs.describe(value)
  return (
    <div className="flex min-w-0 flex-1 flex-col gap-1">
      <div className="flex items-center gap-1">
        <Input value={value ?? ''} onChange={(e) => onChange(e.target.value)} placeholder={placeholder} aria-label={ariaLabel} className="h-8 min-w-0 text-[12.5px]" />
        <VariableMenu groups={refs.groups} onPick={onChange} label={`为${ariaLabel}选择变量`} />
      </div>
      {meaning && (
        <p className={`m-0 break-words text-[11.5px] leading-snug ${meaning.broken ? 'text-destructive' : 'text-muted-foreground'}`}>
          {meaning.broken ? meaning.text : `取 ${meaning.text}`}
        </p>
      )}
    </div>
  )
}

/** 条件表达式：变量名直接写进表达式，点选时接在已有内容后面。 */
export function ExpressionInput({ value, onChange, placeholder, groups, ariaLabel }: {
  value: string | undefined
  onChange: (value: string) => void
  placeholder?: string
  groups: VarGroup[]
  ariaLabel: string
}) {
  const text = value ?? ''
  return (
    <div className="flex items-center gap-1">
      <Input value={text} onChange={(e) => onChange(e.target.value)} placeholder={placeholder} aria-label={ariaLabel} className="h-8 min-w-0 font-mono text-[12.5px]" />
      <VariableMenu groups={groups} onPick={(ref) => onChange(text && !/[\s(]$/.test(text) ? `${text} ${ref}` : text + ref)} label={`为${ariaLabel}选择变量`} />
    </div>
  )
}
