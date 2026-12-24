import { Label } from '@/components/shadcn/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/shadcn/select'
import { listModels, OPTIONS_PAGE, type ModelRef } from '../../api'
import { useAsyncData } from '../../hooks/useAsyncData'

// 备用模型（docs/15 RS-03）：主模型连不上、超时、限流或熔断时，智能体改用它回答。只列启用中的、且不是自己的。
interface Props {
  /** 正在编辑的模型；新建时为空 */
  selfId?: number
  value: number | null
  /** 已保存的备用模型：停用后不在可选列表里，补进去才不会显示空白 */
  saved: ModelRef | null
  onChange: (id: number | null) => void
}

const NONE = 'none'

export default function FallbackModelField({ selfId, value, saved, onChange }: Props) {
  const models = useAsyncData(() => listModels({ ...OPTIONS_PAGE, is_enabled: true }), [], { errorText: '加载模型失败' })
  const enabled = (models.data?.items ?? []).filter((m) => m.id !== selfId).map((m) => ({ id: m.id, name: m.name }))
  const options = saved && !enabled.some((o) => o.id === saved.id) ? [...enabled, { id: saved.id, name: `${saved.name}（已停用）` }] : enabled
  const empty = !models.loading && !models.error && options.length === 0
  return (
    <div className="flex flex-col gap-1.5">
      <Label htmlFor="model-fallback">备用模型</Label>
      <Select value={value === null ? NONE : String(value)} onValueChange={(v) => onChange(v === NONE ? null : Number(v))} disabled={models.loading || empty}>
        <SelectTrigger id="model-fallback" className="h-9 w-full text-[13px]"><SelectValue /></SelectTrigger>
        <SelectContent>
          <SelectItem value={NONE}>不使用备用模型</SelectItem>
          {options.map((o) => <SelectItem key={o.id} value={String(o.id)}>{o.name}</SelectItem>)}
        </SelectContent>
      </Select>
      {models.error
        ? <p className="m-0 text-[12.5px] text-destructive">{models.error}</p>
        : (
          <p className="m-0 text-[12px] leading-relaxed text-muted-foreground">
            {empty
              ? '还没有别的启用中的模型，再接入一个就能选了。'
              : '这个模型连不上、超时、限流或熔断，而且还没开始回答时，智能体改用备用模型回答一次；密钥或参数写错（401 / 400）不会切换。'}
          </p>
        )}
    </div>
  )
}
