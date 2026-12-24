import type { ReactNode } from 'react'
import { Input } from '@/components/shadcn/input'
import { Label } from '@/components/shadcn/label'
import { Switch } from '@/components/shadcn/switch'

// 装配页左栏各分区共用的几块：分区卡片、字段、开关项、可留空的整数。从 ConfigSections 拆出（2026-12-25，该文件近 300 行）
export const sectionId = (key: string) => `agent-section-${key}`

// 分区卡片：section 上带 id，供左栏锚点跳转
export function Section({ id, title, hint, children }: { id: string; title: string; hint?: string; children: ReactNode }) {
  return (
    <section id={sectionId(id)} className="mb-3 rounded-xl border border-border bg-card px-4 py-3.5">
      <h3 className="m-0 text-[14px] font-semibold text-foreground">{title}</h3>
      {hint && <p className="m-0 mt-1 text-[12.5px] leading-relaxed text-muted-foreground">{hint}</p>}
      <div className="mt-3 flex flex-col gap-3.5">{children}</div>
    </section>
  )
}

// 单个字段：标签 + 控件 + 错误（有错时错误顶掉说明文字，避免两行灰字挤在一起）
export function Field({ label, htmlFor, error, hint, children }: {
  label: string
  htmlFor?: string
  error?: string
  hint?: ReactNode
  children: ReactNode
}) {
  return (
    <div className="flex flex-col gap-1.5">
      <Label htmlFor={htmlFor} className="text-[13px]">{label}</Label>
      {children}
      {error
        ? <p className="m-0 text-[12.5px] text-destructive">{error}</p>
        : hint && <p className="m-0 text-[12.5px] text-muted-foreground">{hint}</p>}
    </div>
  )
}

// 开关项：说明在左、开关在右，点标签也能切换
export function SwitchField({ id, label, hint, checked, onChange }: { id: string; label: string; hint: string; checked: boolean; onChange: (on: boolean) => void }) {
  return (
    <div className="flex items-center justify-between gap-4">
      <div className="flex min-w-0 flex-col gap-1">
        <Label htmlFor={id} className="text-[13px]">{label}</Label>
        <p id={`${id}-hint`} className="m-0 text-[12.5px] leading-relaxed text-muted-foreground">{hint}</p>
      </div>
      <Switch id={id} aria-describedby={`${id}-hint`} checked={checked} onCheckedChange={onChange} />
    </div>
  )
}

// 可留空的整数：说明在左、输入框在右，与开关项对齐。空着就是 null（跟随全局），不是 0 —— 两者意思完全不同
export function OptionalNumberField({ id, label, hint, error, value, min, max, onChange }: {
  id: string
  label: string
  hint: string
  error?: string
  value: number | null
  min: number
  max: number
  onChange: (value: number | null) => void
}) {
  return (
    <div className="flex items-center justify-between gap-4">
      <div className="flex min-w-0 flex-col gap-1">
        <Label htmlFor={id} className="text-[13px]">{label}</Label>
        <p id={`${id}-hint`} className={`m-0 text-[12.5px] leading-relaxed ${error ? 'text-destructive' : 'text-muted-foreground'}`}>{error ?? hint}</p>
      </div>
      <Input
        id={id}
        type="number"
        min={min}
        max={max}
        step={1}
        value={value ?? ''}
        placeholder="跟随全局"
        aria-describedby={`${id}-hint`}
        aria-invalid={!!error}
        className="h-9 w-[104px] shrink-0 text-[13px]"
        onChange={(e) => onChange(e.target.value.trim() === '' ? null : Number(e.target.value))}
      />
    </div>
  )
}
