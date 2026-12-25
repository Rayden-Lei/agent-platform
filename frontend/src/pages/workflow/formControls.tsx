import { useState } from 'react'
import { Input } from '@/components/shadcn/input'
import { Label } from '@/components/shadcn/label'
import type { RemoteSearch } from '../../hooks/useOptionSearch'
import RefInput, { type RefContext } from './RefInput'

// 节点配置表单的基础控件。从 NodeConfigForm 拆出（2026-11-29，该文件 364 行），写法未改；
// Choices 新增了服务端搜索（下拉选项超过一页时，docs/09 第 3 节）。

// 字段壳：标签 + 控件 + 错误（错误时标红边框）
export function Field({ label, children, error }: { label: string; children: React.ReactNode; error?: boolean }) {
  return (
    <div className="flex flex-col gap-1.5">
      <Label className="text-[12.5px]">{label}</Label>
      <div className={error ? 'text-destructive [&_input]:border-destructive [&_textarea]:border-destructive' : undefined}>{children}</div>
    </div>
  )
}

export function TextArea({ id, value, onChange, rows = 2, placeholder }: { id?: string; value?: string; onChange: (v: string) => void; rows?: number; placeholder?: string }) {
  return (
    <textarea
      id={id}
      rows={rows}
      value={value ?? ''}
      placeholder={placeholder}
      onChange={(e) => onChange(e.target.value)}
      className="w-full resize-y rounded-md border border-border-strong bg-transparent px-2.5 py-1.5 font-mono text-[12.5px] leading-relaxed text-foreground outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50"
    />
  )
}

export function NumberInput({ value, onChange, min, max }: { value?: number; onChange: (v: number) => void; min: number; max: number }) {
  return (
    <Input
      type="number"
      min={min}
      max={max}
      value={value ?? ''}
      onChange={(e) => onChange(Number(e.target.value))}
      onBlur={(e) => {
        const n = Number(e.target.value)
        // 与 antd InputNumber 一致：失焦时钳到范围内
        if (!Number.isFinite(n)) { onChange(min); return }
        if (n < min) onChange(min)
        else if (n > max) onChange(max)
      }}
      className="h-8 text-[12.5px]"
    />
  )
}

// 原生 select：选项不多时最省事、键盘可达。search 是 useOptionSearch 的 remote / onSearch：remote 时上方出搜索框走服务端。
// 已选中但不在当前列表里的值（搜索结果里没有它、它不在第一页、或对象已删除）补一项显示出来，
// 否则 select 会退回"请选择"，看上去像没选，保存时却仍带着这个值。selectedLabel 是查到的名称，查不到显示编号。
export function Choices({ value, options, onChange, placeholder, search, selectedLabel }: {
  value?: string | number
  options: { value: any; label: string }[]
  onChange: (v: any) => void
  placeholder: string
  search?: RemoteSearch
  selectedLabel?: string
}) {
  const [keyword, setKeyword] = useState('')
  const hasValue = value !== undefined && value !== null && value !== ''
  const listed = hasValue && options.some((o) => String(o.value) === String(value))
  const all = hasValue && !listed ? [{ value, label: selectedLabel ?? `#${value}` }, ...options] : options
  return (
    <div className="flex flex-col gap-1">
      {search?.remote && (
        <Input
          value={keyword}
          onChange={(e) => { setKeyword(e.target.value); search.onSearch(e.target.value) }}
          placeholder="超过 100 个，输入名称搜索"
          aria-label={`搜索${placeholder.replace(/^选择/, '')}`}
          className="h-7 text-[12px]"
        />
      )}
      <select
        value={value ?? ''}
        onChange={(e) => {
          const raw = e.target.value
          const hit = all.find((o) => String(o.value) === raw)
          onChange(hit ? hit.value : raw)
        }}
        className="h-8 w-full rounded-md border border-border-strong bg-transparent px-2 text-[12.5px] text-foreground outline-none focus-visible:border-ring"
      >
        <option value="">{placeholder}</option>
        {all.map((o) => <option key={String(o.value)} value={String(o.value)}>{o.label}</option>)}
      </select>
    </div>
  )
}

// 声明列表编辑器（开始节点的输入变量、结束节点的输出共用）：
// 就是一个小型表格，新增 / 删除 / 逐字段编辑；空行的 name 在保存时被过滤掉，不会写进图里。
// kind=ref 的字段填的是变量引用，带变量选择器（此时必须给 refs）
interface DeclField { key: string; placeholder?: string; width?: string; kind?: 'type' | 'ref' }

export function DeclarationList({ label, hint, rows, fields, onChange, refs, max }: {
  label: string
  hint: string
  rows: any[]
  fields: DeclField[]
  onChange: (rows: any[]) => void
  refs?: RefContext
  max?: number // 最多几行，到了就不再给「添加」
}) {
  const set = (i: number, key: string, value: string) => onChange(rows.map((r, idx) => (idx === i ? { ...r, [key]: value } : r)))
  const remove = (i: number) => onChange(rows.filter((_, idx) => idx !== i))
  return (
    <div className="flex flex-col gap-2">
      <div className="flex items-center justify-between">
        <Label className="text-[12.5px]">{label}</Label>
        {(max === undefined || rows.length < max) && (
          <button
            type="button"
            className="text-[12px] text-primary hover:underline"
            onClick={() => onChange([...rows, {}])}
          >
            + 添加
          </button>
        )}
      </div>
      {!rows.length && <p className="m-0 text-[12px] leading-relaxed text-muted-foreground">{hint}</p>}
      {rows.map((row, i) => {
        // 面板只有 320px 宽，四个控件排一行会把每个输入框压到 30px 以下（实测只剩"黑""讷"两个残字）。
        // 拆两行：第一行是标识（名字 + 类型 + 删），第二行是补充（默认值 + 说明），都保持可读宽度。
        const primary = fields[0]
        const typeField = fields.find((f) => f.kind === 'type')
        const rest = fields.filter((f) => f !== primary && f !== typeField)
        return (
          <div key={i} className="flex flex-col gap-1.5 rounded-md border border-border bg-secondary/40 p-2">
            <div className="flex items-center gap-1.5">
              <Input
                value={row[primary.key] ?? ''}
                placeholder={primary.placeholder}
                onChange={(e) => set(i, primary.key, e.target.value)}
                className="h-7 min-w-0 flex-1 text-[12.5px]"
              />
              {typeField && (
                <select
                  value={row[typeField.key] || 'text'}
                  onChange={(e) => set(i, typeField.key, e.target.value)}
                  className="h-7 shrink-0 rounded-md border border-border-strong bg-transparent px-1 text-[12px] text-foreground outline-none focus-visible:border-ring"
                >
                  <option value="text">文本</option>
                  <option value="number">数字</option>
                  <option value="integer">整数</option>
                  <option value="boolean">布尔</option>
                </select>
              )}
              <button type="button" aria-label="删除这一行" className="shrink-0 rounded px-1 text-[12px] text-muted-foreground hover:text-destructive" onClick={() => remove(i)}>×</button>
            </div>
            {rest.length > 0 && (
              <div className="flex items-center gap-1.5">
                {rest.map((f) => (f.kind === 'ref' && refs ? (
                  <RefInput
                    key={f.key}
                    value={row[f.key]}
                    onChange={(v) => set(i, f.key, v)}
                    placeholder={f.placeholder}
                    refs={refs}
                    ariaLabel={`${row[primary.key] || `第 ${i + 1} 个${label}`}的来源`}
                  />
                ) : (
                  <Input
                    key={f.key}
                    value={row[f.key] ?? ''}
                    placeholder={f.placeholder}
                    onChange={(e) => set(i, f.key, e.target.value)}
                    className="h-7 min-w-0 flex-1 text-[12px]"
                  />
                )))}
              </div>
            )}
          </div>
        )
      })}
      {rows.length > 0 && <p className="m-0 text-[11.5px] leading-relaxed text-muted-foreground">{hint}</p>}
    </div>
  )
}
