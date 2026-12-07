import { Info, RotateCcw } from 'lucide-react'
import { Input } from '@/components/shadcn/input'
import { Skeleton } from '@/components/shadcn/skeleton'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/shadcn/tooltip'
import type { SystemSettingItem, SystemSettings } from '../../api'
import ErrorState from '../common/ErrorState'
import Badge from '../ui/Badge'
import Button from '../ui/Button'

// 系统参数页签的内容（原 SystemSettings 页正文原样搬进来，2026-12-06 改成多页签）：
// 草稿态与已保存值分开，改动先落 draft、点保存才提交；null 表示"恢复默认"（删掉库里的覆盖，回到 .env）。
type Draft = Record<string, number | string | null>

// 参数一行：标签行（含来源 / 待保存徽章）、输入控件 + 范围说明、参数用途说明。
// 按 kind 分三种控件：int/float 用数字框并按范围夹取；str 用文本框；
// secret 用密码框——值永远读不回来（后端只给 masked），所以"已配置"时显示掩码占位，
// 输入新值即覆盖，留空保存即清除。
function SettingRow({ item, draft, canEdit, onEdit }: {
  item: SystemSettingItem
  draft: Draft
  canEdit: boolean
  onEdit: (item: SystemSettingItem, value: number | string | null) => void
}) {
  const pending = item.key in draft
  const value = pending ? draft[item.key] : item.value
  const isSecret = item.kind === 'secret'
  const isText = item.kind === 'str' || isSecret
  const shown = value === null ? item.default : value
  const clamp = () => {
    if (isText || typeof shown !== 'number') return
    const next = Math.min(item.max, Math.max(item.min, shown))
    if (next !== shown) onEdit(item, next)
  }
  return (
    <div className="flex flex-col gap-1.5 border-b border-border px-4 py-3 last:border-b-0">
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="text-[13.5px] font-medium text-foreground">{item.label}</span>
        {item.source === 'db' && !pending && (
          <Tooltip>
            <TooltipTrigger asChild>
              <span><Badge tone="info">已调整</Badge></span>
            </TooltipTrigger>
            <TooltipContent>{`${item.updated_by || '未知'} 于 ${item.updated_at?.slice(0, 19).replace('T', ' ')} 改的，默认值 ${item.default}`}</TooltipContent>
          </Tooltip>
        )}
        {pending && <Badge tone="warning">{draft[item.key] === null ? '待恢复默认' : '待保存'}</Badge>}
      </div>

      <div className="flex flex-wrap items-center gap-2">
        {isText ? (
          <Input
            type={isSecret ? 'password' : 'text'}
            // secret 的值读不回来：已配置时输入框留空，用 placeholder 显示掩码，
            // 让使用者知道"这里有一把钥匙"而不暴露它；输入即覆盖，留空保存则清除
            value={pending ? String(value ?? '') : ''}
            placeholder={isSecret
              ? (item.configured ? `已配置 ${item.masked}（留空则保持，输入新值则覆盖）` : '未配置')
              : (item.placeholder || String(shown ?? ''))}
            disabled={!canEdit}
            aria-label={item.label}
            className="h-9 w-full max-w-[420px]"
            onChange={(e) => onEdit(item, e.target.value)}
          />
        ) : (
          <Input
            type="number"
            value={String(shown)}
            min={item.min}
            max={item.max}
            step={item.step}
            disabled={!canEdit}
            aria-label={item.label}
            className="h-9 w-[140px]"
            onChange={(e) => onEdit(item, e.target.value === '' ? item.value : Number(e.target.value))}
            onBlur={clamp}
          />
        )}
        {item.unit && <span className="text-[12.5px] text-muted-foreground">{item.unit}</span>}
        {!isText && <span className="text-[12px] text-muted-foreground">范围 {item.min}～{item.max}，默认 {item.default}</span>}
        {isSecret && !pending && item.configured && (
          <Badge tone="success">已配置</Badge>
        )}
        {canEdit && (item.source === 'db' || pending) && (
          <Button size="sm" variant="ghost" icon={<RotateCcw className="size-3.5" />} onClick={() => onEdit(item, null)}>恢复默认</Button>
        )}
      </div>

      <span className="text-[12px] leading-relaxed text-muted-foreground">{item.description}</span>
    </div>
  )
}

interface Props {
  data: SystemSettings | null
  loading: boolean
  error: string | null
  draft: Draft
  canEdit: boolean
  onEdit: (item: SystemSettingItem, value: number | string | null) => void
  onRetry: () => void
}

export default function SettingsPanel({ data, loading, error, draft, canEdit, onEdit, onRetry }: Props) {
  if (loading && !data) {
    return (
      <div className="flex flex-col gap-3">
        {[0, 1].map((i) => (
          <div key={i} className="flex flex-col gap-2.5 rounded-xl border border-border bg-card p-4">
            <Skeleton className="h-4 w-32" />
            <Skeleton className="h-3 w-full" />
            <Skeleton className="h-3 w-4/5" />
          </div>
        ))}
      </div>
    )
  }
  if (error && !data) return <ErrorState message={error} onRetry={onRetry} />
  if (!data) return null
  return (
    <div className="flex flex-col gap-3">
      {!canEdit && (
        <div className="flex items-start gap-2 rounded-lg border border-border bg-secondary px-3 py-2">
          <Info className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
          <p className="m-0 text-[13.5px] text-foreground">只有管理员能修改参数，当前为只读</p>
        </div>
      )}
      {data.groups.map((group) => (
        <section key={group.key} className="overflow-hidden rounded-xl border border-border bg-card">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-4 py-2.5">
            <h3 className="m-0 text-[13.5px] font-semibold text-foreground">{group.label}</h3>
            <span className="text-[12px] text-muted-foreground">{group.description}</span>
          </div>
          <div>
            {data.items.filter((i) => i.group === group.key).map((item) => (
              <SettingRow key={item.key} item={item} draft={draft} canEdit={canEdit} onEdit={onEdit} />
            ))}
          </div>
        </section>
      ))}
    </div>
  )
}

export type { Draft }
