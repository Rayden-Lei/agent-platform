import { Plus, Trash2 } from 'lucide-react'
import { Checkbox } from '@/components/shadcn/checkbox'
import { Input } from '@/components/shadcn/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/shadcn/select'
import Button from '../ui/Button'
import type { ToolParamLocation } from '../../api'
import { emptyRow, LOCATION_LABEL, PARAM_TYPE_LABEL, type ParamRow, type ParamRowType } from './toolParams'

// HTTP 工具参数声明编辑器（FR-030）：编辑 config.parameters（docs/03 4.2 的 JSON Schema 子集）。
// 每个参数两行：第一行是名称、类型、位置、必填，第二行是说明、枚举、对方接口里的名字。
// 一行放八列在抽屉里每列都太窄，手机上更没法填。合法性由后端 422 兜底，这里只做"名称非空"这类提示。

// 下拉里表示"自动"的哨兵值：Radix Select 不允许空字符串作为 value
const AUTO = 'auto'
const MAX_PARAMS = 20

interface Props {
  value: ParamRow[]
  onChange: (rows: ParamRow[]) => void
}

export default function ToolParamsEditor({ value, onChange }: Props) {
  const update = (key: number, patch: Partial<ParamRow>) => onChange(value.map((r) => (r.key === key ? { ...r, ...patch } : r)))

  return (
    <div className="flex flex-col gap-2">
      <div className="overflow-hidden rounded-lg border border-border">
        {value.length === 0 && (
          <p className="m-0 px-3 py-4 text-center text-[12.5px] text-muted-foreground">未声明参数：模型只能以空参数调用该工具</p>
        )}
        {value.map((r, i) => (
          <ParamItem key={r.key} row={r} first={i === 0} onChange={(patch) => update(r.key, patch)} onRemove={() => onChange(value.filter((x) => x.key !== r.key))} />
        ))}
      </div>
      <div>
        <Button size="sm" variant="secondary" icon={<Plus />} disabled={value.length >= MAX_PARAMS} onClick={() => onChange([...value, emptyRow()])}>添加参数</Button>
      </div>
    </div>
  )
}

function ParamItem({ row, first, onChange, onRemove }: { row: ParamRow; first: boolean; onChange: (patch: Partial<ParamRow>) => void; onRemove: () => void }) {
  const field = 'h-8 text-[12.5px]'
  return (
    <div className={`flex flex-col gap-2 px-3 py-2.5 ${first ? '' : 'border-t border-border'}`}>
      <div className="flex flex-wrap items-center gap-2">
        <Input
          value={row.name} aria-label="参数名" placeholder="参数名，如 city" aria-invalid={!row.name.trim()}
          className={`${field} min-w-[150px] flex-1 font-mono aria-invalid:border-destructive`}
          onChange={(e) => onChange({ name: e.target.value })}
        />
        {/* 改成非字符串类型时清掉枚举值：后端不接受非 string 的 enum */}
        <Select value={row.type} onValueChange={(v) => onChange({ type: v as ParamRowType, enumText: v === 'string' ? row.enumText : '' })}>
          <SelectTrigger size="sm" className="w-[116px] text-[12.5px]" aria-label="类型"><SelectValue /></SelectTrigger>
          <SelectContent>
            {Object.entries(PARAM_TYPE_LABEL).map(([v, label]) => <SelectItem key={v} value={v}>{label}</SelectItem>)}
          </SelectContent>
        </Select>
        {/* 路径参数一定是必填：地址里的占位符没有值就发不出去 */}
        <Select value={row.location || AUTO} onValueChange={(v) => onChange({ location: v === AUTO ? '' : v as ToolParamLocation, ...(v === 'path' ? { required: true } : {}) })}>
          <SelectTrigger size="sm" className="w-[124px] text-[12.5px]" aria-label="位置"><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value={AUTO}>自动放置</SelectItem>
            {Object.entries(LOCATION_LABEL).map(([v, label]) => <SelectItem key={v} value={v}>{label}</SelectItem>)}
          </SelectContent>
        </Select>
        <label className="flex h-8 items-center gap-1.5 text-[12.5px] text-muted-foreground">
          <Checkbox checked={row.required} disabled={row.location === 'path'} onCheckedChange={(v) => onChange({ required: v === true })} />
          必填
        </label>
        <Button size="sm" variant="ghost" aria-label="删除该参数" onClick={onRemove}><Trash2 className="size-3.5 text-destructive" /></Button>
      </div>
      <div className="flex flex-wrap gap-2">
        <Input value={row.description} aria-label="说明" placeholder="给模型看的参数含义" className={`${field} min-w-[200px] flex-[2]`} onChange={(e) => onChange({ description: e.target.value })} />
        {row.type === 'string' && (
          <Input value={row.enumText} aria-label="枚举值" placeholder="可选值，逗号分隔" className={`${field} min-w-[130px] flex-1`} onChange={(e) => onChange({ enumText: e.target.value })} />
        )}
        {row.location !== 'whole_body' && (
          <Input value={row.remoteName} aria-label="对方接口里的名字" placeholder="对方接口里的名字，默认相同" className={`${field} min-w-[130px] flex-1`} onChange={(e) => onChange({ remoteName: e.target.value })} />
        )}
      </div>
    </div>
  )
}
