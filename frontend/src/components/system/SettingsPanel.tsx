import { Info, RotateCcw } from 'lucide-react'
import { Input } from '@/components/shadcn/input'
import { Skeleton } from '@/components/shadcn/skeleton'
import { Switch } from '@/components/shadcn/switch'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/shadcn/tooltip'
import type { SystemSettingItem, SystemSettings, SystemSettingValue } from '../../api'
import ErrorState from '../common/ErrorState'
import Badge from '../ui/Badge'
import Button from '../ui/Button'

// 系统参数页签的内容（原 SystemSettings 页正文原样搬进来，2026-12-06 改成多页签）：
// 草稿态与已保存值分开，改动先落 draft、点保存才提交；null 表示"恢复默认"（删掉库里的覆盖，回到 .env）。
// 2026-12-08：从"每项一张纵向大卡片"改成分组内的参数列表：参数 / 当前值 / 说明 / 操作四列，
// 行高收到一行输入控件的高度，一屏能扫完全部参数；窄屏（< xl）退化为标签、控件、说明依次堆叠。
type Draft = Record<string, SystemSettingValue>

const shownDefault = (item: SystemSettingItem) => (typeof item.default === 'boolean' ? (item.default ? '开启' : '关闭') : item.default)

// 桌面列表的列宽：表头与数据行共用同一套，保证列纵向对齐。
// 操作列固定 96px：恢复默认按钮只在"页面改过 / 待保存"的行出现，固定宽度避免各行说明列宽跳动。
const ROW_GRID = 'xl:grid xl:grid-cols-[180px_320px_minmax(0,1fr)_96px] xl:items-center xl:gap-x-4'

// 参数一行：参数名（含来源 / 待保存徽章）、输入控件与范围、参数用途说明、恢复默认。
// 按 kind 分四种控件：int/float 用数字框并按范围夹取；bool 用开关；str 用文本框；
// secret 用密码框——值永远读不回来（后端只给 masked），所以"已配置"时显示掩码占位，
// 输入新值即覆盖，留空保存即清除。
function SettingRow({ item, draft, canEdit, onEdit }: {
  item: SystemSettingItem
  draft: Draft
  canEdit: boolean
  onEdit: (item: SystemSettingItem, value: SystemSettingValue) => void
}) {
  const pending = item.key in draft
  const value = pending ? draft[item.key] : item.value
  const isSecret = item.kind === 'secret'
  const isText = item.kind === 'str' || isSecret
  const isBool = item.kind === 'bool'
  const shown = value === null ? item.default : value
  const clamp = () => {
    if (isText || typeof shown !== 'number') return
    const next = Math.min(item.max, Math.max(item.min, shown))
    if (next !== shown) onEdit(item, next)
  }
  return (
    <div className={`border-b border-border px-4 py-2.5 last:border-b-0 ${ROW_GRID}`}>
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="text-[13.5px] font-medium text-foreground">{item.label}</span>
        {item.source === 'db' && !pending && (
          <Tooltip>
            <TooltipTrigger asChild>
              <span><Badge tone="info">已调整</Badge></span>
            </TooltipTrigger>
            <TooltipContent>{`${item.updated_by || '未知'} 于 ${item.updated_at?.slice(0, 19).replace('T', ' ')} 改的，默认值 ${shownDefault(item)}`}</TooltipContent>
          </Tooltip>
        )}
        {pending && <Badge tone="warning">{draft[item.key] === null ? '待恢复默认' : '待保存'}</Badge>}
      </div>

      <div className="mt-2 flex flex-wrap items-center gap-2 xl:mt-0">
        {isBool ? (
          <>
            <Switch checked={shown === true} disabled={!canEdit} aria-label={item.label} onCheckedChange={(on) => onEdit(item, on)} />
            <span className="text-[12.5px] text-muted-foreground">{shown === true ? '开启' : '关闭'}，默认{shownDefault(item)}</span>
          </>
        ) : isText ? (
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
            className="h-8 w-full max-w-[320px] text-[13px]"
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
            className="h-8 w-[120px] text-[13px]"
            onChange={(e) => onEdit(item, e.target.value === '' ? item.value : Number(e.target.value))}
            onBlur={clamp}
          />
        )}
        {item.unit && <span className="text-[12.5px] text-muted-foreground">{item.unit}</span>}
        {!isText && !isBool && <span className="whitespace-nowrap text-[12px] text-muted-foreground">范围 {item.min}～{item.max}，默认 {item.default}</span>}
        {isSecret && !pending && item.configured && (
          <Badge tone="success">已配置</Badge>
        )}
      </div>

      <p className="m-0 mt-1.5 text-[12px] leading-relaxed text-muted-foreground xl:mt-0">{item.description}</p>

      <div className="mt-1 xl:mt-0 xl:justify-self-end">
        {/* 操作列始终给出"恢复默认"，当前就是默认值的行置灰：表头写了"操作"，就不该是一列空白；
            只有库里有覆盖（source=db）或草稿里改过（pending）时才可点。 */}
        {canEdit && (
          <Button
            size="sm"
            variant="ghost"
            icon={<RotateCcw className="size-3.5" />}
            disabled={item.source === 'default' && !pending}
            title={item.source === 'default' && !pending ? '当前就是默认值，无需恢复' : '恢复为配置文件里的默认值'}
            // 禁用态不要整颗透明到看不见：操作列常显，默认值行要能看出"这里有个恢复默认、只是当前不可用"；
            // 可点的行（库里有覆盖 / 草稿改过）用前景色，和不可用的灰拉开区别
            className={item.source === 'db' || pending ? 'text-foreground' : 'disabled:opacity-100 disabled:text-muted-foreground/50'}
            onClick={() => onEdit(item, null)}
          >
            恢复默认
          </Button>
        )}
      </div>
    </div>
  )
}

// 列表表头：只在桌面出现；浅底与 DataTable 的表头同色，视觉上把设置项归成"参数清单"。
function ListHeader() {
  return (
    <div className={`hidden border-b border-border px-4 py-2 text-[12px] font-semibold text-muted-foreground ${ROW_GRID}`} style={{ background: 'var(--bg-soft-2)' }}>
      <span>参数</span>
      <span>当前值</span>
      <span>说明</span>
      <span className="text-right">操作</span>
    </div>
  )
}

interface Props {
  data: SystemSettings | null
  loading: boolean
  error: string | null
  draft: Draft
  canEdit: boolean
  onEdit: (item: SystemSettingItem, value: SystemSettingValue) => void
  onRetry: () => void
}

export default function SettingsPanel({ data, loading, error, draft, canEdit, onEdit, onRetry }: Props) {
  if (loading && !data) {
    return (
      <div className="flex flex-col gap-3">
        {[0, 1].map((i) => (
          <div key={i} className="overflow-hidden rounded-xl border border-border bg-card">
            <div className="flex items-center justify-between gap-2 border-b border-border px-4 py-2.5">
              <Skeleton className="h-4 w-24" />
              <Skeleton className="h-3 w-56" />
            </div>
            <div className="flex flex-col">
              {[0, 1, 2, 3].map((j) => (
                <div key={j} className="flex flex-wrap items-center gap-4 border-b border-border px-4 py-3 last:border-b-0">
                  <Skeleton className="h-3.5 w-32" />
                  <Skeleton className="h-8 w-[120px]" />
                  <Skeleton className="h-3 min-w-0 flex-1" />
                </div>
              ))}
            </div>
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
            <ListHeader />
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
