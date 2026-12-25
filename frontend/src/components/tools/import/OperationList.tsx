import { memo, useMemo, useState } from 'react'
import { Checkbox } from '@/components/shadcn/checkbox'
import { Input } from '@/components/shadcn/input'
import type { OpenApiOperation } from '../../../api'
import SearchInput from '../../common/SearchInput'
import Badge from '../../ui/Badge'
import { LOCATION_LABEL } from '../toolParams'
import type { OpenApiImport } from './useOpenApiImport'

// 文档里的全部接口：勾选、改名、看参数。导入不了的也列出来并写明原因，不悄悄丢掉。
interface Props { state: OpenApiImport; operations: OpenApiOperation[] }

export default function OperationList({ state, operations }: Props) {
  const [q, setQ] = useState<string | undefined>()
  const { available, selected, toggle, nameOf, rename, done, failures } = state
  const shown = useMemo(() => {
    const keyword = q?.trim().toLowerCase()
    return keyword ? operations.filter((op) => [op.key, op.name, op.description, ...op.tags].some((x) => x.toLowerCase().includes(keyword))) : operations
  }, [operations, q])
  // 全选只作用于搜出来的那些：先搜"订单"再全选，正是分批挑选的用法
  const shownKeys = useMemo(() => new Set(shown.map((op) => op.key)), [shown])
  const selectable = useMemo(() => available.filter((op) => shownKeys.has(op.key)).map((op) => op.key), [available, shownKeys])
  const picked = selectable.filter((k) => selected.has(k)).length
  const allState = picked === 0 ? false : picked === selectable.length ? true : 'indeterminate'

  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <label className="flex items-center gap-2 text-[13px] font-medium">
          <Checkbox checked={allState} disabled={!selectable.length} onCheckedChange={(v) => toggle(selectable, v === true)} aria-label="全选" />
          接口 <span className="font-normal text-muted-foreground">共 {operations.length} 个，已选 {selected.size} 个</span>
        </label>
        <div className="ml-auto"><SearchInput value={q} onChange={setQ} placeholder="搜索路径 / 名称 / 说明" /></div>
      </div>
      <div className="overflow-hidden rounded-lg border border-border">
        {shown.map((op) => (
          <OperationRow key={op.key} op={op} name={nameOf(op)} checked={selected.has(op.key)} imported={done.has(op.key)} failure={failures[op.key]} onToggle={toggle} onRename={rename} />
        ))}
        {!shown.length && <p className="m-0 px-3 py-6 text-center text-[12.5px] text-muted-foreground">没有匹配的接口</p>}
      </div>
    </div>
  )
}

interface RowProps {
  op: OpenApiOperation
  name: string
  checked: boolean
  imported: boolean
  failure?: string
  onToggle: (keys: string[], on: boolean) => void
  onRename: (key: string, name: string) => void
}

// memo：一份文档最多 500 个接口，改一个名字不该让整张表重渲染
const OperationRow = memo(function OperationRow({ op, name, checked, imported, failure, onToggle, onRename }: RowProps) {
  const disabled = !!op.error || imported
  const params = Object.entries(op.parameters.properties)
  const summary = params.map(([n, p]) => `${n}${op.parameters.required.includes(n) ? '*' : ''}（${p.location ? LOCATION_LABEL[p.location] : ''}）`).join('、')
  const warning = failure ?? (op.name_taken && name === op.name && !imported ? '名称已被别的工具占用，改个名字再导入' : undefined)
  return (
    <div className="flex items-start gap-2.5 border-t border-border px-3 py-2.5 first:border-t-0">
      <Checkbox className="mt-1" checked={checked} disabled={disabled} onCheckedChange={(v) => onToggle([op.key], v === true)} aria-label={`选择 ${op.key}`} />
      <div className="flex min-w-0 flex-1 flex-wrap items-start gap-x-3 gap-y-1.5">
        <div className="min-w-[220px] flex-1">
          <div className="flex min-w-0 items-center gap-1.5">
            <Badge tone="info">{op.method}</Badge>
            <code className="min-w-0 truncate text-[12.5px]" title={op.path}>{op.path}</code>
          </div>
          <p className="m-0 mt-0.5 line-clamp-2 text-[12.5px] text-muted-foreground" title={op.description}>{op.description}</p>
          {op.error ? <p className="m-0 mt-0.5 text-[12px] text-destructive">不能导入：{op.error}</p> : (
            <p className="m-0 mt-0.5 truncate text-[12px] text-muted-foreground" title={summary}>{params.length ? `${params.length} 个参数：${summary}` : '没有参数'}</p>
          )}
          {op.notes.map((n) => <p key={n} className="m-0 mt-0.5 text-[12px] text-[var(--warning)]">{n}</p>)}
        </div>
        {!op.error && (
          <div className="w-full sm:w-[260px]">
            {imported ? <Badge tone="success">已导入为 {name}</Badge> : (
              <Input value={name} maxLength={64} aria-label={`${op.key} 的工具名`} aria-invalid={!!warning} className="h-8 font-mono text-[12.5px] aria-invalid:border-destructive" onChange={(e) => onRename(op.key, e.target.value)} />
            )}
            {warning && <p className="m-0 mt-1 text-[12px] text-destructive">{warning}</p>}
          </div>
        )}
      </div>
    </div>
  )
})
