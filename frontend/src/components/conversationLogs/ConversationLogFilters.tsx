import { X } from 'lucide-react'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/shadcn/select'
import { listAgents, listModels, listWorkflows, OPTIONS_PAGE, type ConversationLogRow } from '../../api'
import { useAsyncData } from '../../hooks/useAsyncData'
import { statusLabel, statusOptions } from '../../constants/status'
import DateRangeFilter from '../common/DateRangeFilter'
import SearchInput from '../common/SearchInput'
import SearchSelect, { type SearchSelectOption } from '../common/SearchSelect'
import FilterBar from '../layout/FilterBar'

// 对话日志筛选条：标题 / 渠道 / 对话类型 / 对象 / 创建时间；值由页面用 useQueryState 放进 URL。
// 发起人与终端用户没有下拉（用户列表只有管理员能取、访客 id 是随机串），由表格里点选带入，这里显示为可关闭的标签。
// 用 type 而不是 interface：useQueryState 要求隐式索引签名
export type ConversationLogFilterValues = {
  q?: string
  channel?: string
  kind?: string
  target_id?: string
  user_id?: string
  end_user?: string
  created_from?: string
  created_to?: string
}

interface Props {
  values: ConversationLogFilterValues
  onChange: (patch: Partial<ConversationLogFilterValues>) => void
  onReset: () => void
  onRefresh: () => void
  loading?: boolean
  /** 当前按发起人筛选时他的用户名；列表为空时取不到，退回显示编号 */
  userName?: string | null
}

// 与后端 q 的 max_length 一致：超长不进请求，免得列表被 422
const TITLE_MAX_LENGTH = 64

const toOptions = (rows: { id: number; name: string }[]): SearchSelectOption[] => rows.map((r) => ({ value: String(r.id), label: r.name }))
// 各类型对象的选项来源；下拉各取前 100 条（docs/07 第 7 节）
const TARGET_LOADERS: Record<ConversationLogRow['kind'], () => Promise<SearchSelectOption[]>> = {
  agent: async () => toOptions((await listAgents(OPTIONS_PAGE)).items),
  model: async () => toOptions((await listModels(OPTIONS_PAGE)).items),
  workflow: async () => toOptions((await listWorkflows(OPTIONS_PAGE)).items),
}

function FilterChip({ label, onRemove }: { label: string; onRemove: () => void }) {
  return (
    <span className="inline-flex h-8 max-w-[240px] items-center gap-1 rounded-lg border border-border bg-secondary px-2 text-[12.5px] text-foreground">
      <span className="truncate" title={label}>{label}</span>
      <button type="button" aria-label={`移除筛选：${label}`} onClick={onRemove} className="shrink-0 rounded p-0.5 text-muted-foreground hover:text-foreground">
        <X className="size-3.5" />
      </button>
    </span>
  )
}

export default function ConversationLogFilters({ values, onChange, onReset, onRefresh, loading, userName }: Props) {
  const load = values.kind ? TARGET_LOADERS[values.kind as ConversationLogRow['kind']] : undefined
  const targets = useAsyncData(() => (load ? load() : Promise.resolve([])), [values.kind], { auto: !!load, errorText: '加载对象列表失败' })

  return (
    <FilterBar onReset={onReset} onRefresh={onRefresh} loading={loading} activeCount={Object.values(values).filter(Boolean).length}>
      <SearchInput value={values.q} onChange={(q) => onChange({ q: q?.trim().slice(0, TITLE_MAX_LENGTH) || undefined })} placeholder="搜索会话标题" />

      <Select value={values.channel ?? 'all'} onValueChange={(v) => onChange({ channel: v === 'all' ? undefined : v })}>
        <SelectTrigger size="sm" className="w-[120px] text-[13px]" aria-label="渠道"><SelectValue placeholder="渠道" /></SelectTrigger>
        <SelectContent>
          <SelectItem value="all">全部渠道</SelectItem>
          {statusOptions('conversationChannel').map((o) => <SelectItem key={o.value} value={o.value}>{o.label}</SelectItem>)}
        </SelectContent>
      </Select>

      {/* 换类型要同时清掉对象：三种对象的编号各算各的，留着旧编号会查到另一种类型里同号的对象 */}
      <Select value={values.kind ?? 'all'} onValueChange={(v) => onChange({ kind: v === 'all' ? undefined : v, target_id: undefined })}>
        <SelectTrigger size="sm" className="w-[120px] text-[13px]" aria-label="对话类型"><SelectValue placeholder="对话类型" /></SelectTrigger>
        <SelectContent>
          <SelectItem value="all">全部类型</SelectItem>
          {statusOptions('conversationKind').map((o) => <SelectItem key={o.value} value={o.value}>{o.label}</SelectItem>)}
        </SelectContent>
      </Select>

      {load && (
        <SearchSelect
          value={values.target_id}
          onChange={(v) => onChange({ target_id: v })}
          placeholder={statusLabel('conversationKind', values.kind)}
          options={targets.data ?? []}
          error={targets.error}
          width={160}
        />
      )}

      {values.user_id && <FilterChip label={`发起人：${userName || `#${values.user_id}`}`} onRemove={() => onChange({ user_id: undefined })} />}
      {values.end_user && <FilterChip label={`终端用户：${values.end_user}`} onRemove={() => onChange({ end_user: undefined })} />}

      <DateRangeFilter
        value={values.created_from && values.created_to ? [values.created_from, values.created_to] : null}
        onChange={(range) => onChange({ created_from: range?.[0], created_to: range?.[1] })}
      />
    </FilterBar>
  )
}
