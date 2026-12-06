import { useEffect, useState } from 'react'
import { ChevronDown, X } from 'lucide-react'
import { Input } from '@/components/shadcn/input'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/shadcn/popover'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/shadcn/select'
import { listAgents, listApiKeys, listWorkflows, OPTIONS_PAGE } from '../../api'
import { useAsyncData } from '../../hooks/useAsyncData'
import { statusOptions } from '../../constants/status'
import DateRangeFilter from '../common/DateRangeFilter'
import FilterTrigger from '../common/FilterTrigger'
import FilterBar from '../../components/layout/FilterBar'

// 运行记录筛选条：类型 / 状态 / 来源 / 智能体 / 工作流 / API Key / 关键词 / 发起时间区间；
// 值由页面用 useQueryState 放进 URL。model_id 只从模型页链接带入，显示为可关闭标签。
// 用 type 而不是 interface：useQueryState 要求隐式索引签名（interface 没有）
export type RunFilterValues = {
  run_type?: string
  status?: string
  source?: string
  agent_id?: string
  workflow_id?: string
  model_id?: string
  api_key_id?: string
  q?: string
  started_from?: string
  started_to?: string
}
interface Props {
  values: RunFilterValues
  onChange: (patch: Partial<RunFilterValues>) => void
  onReset: () => void
  onRefresh: () => void
  onExport: () => void
  loading?: boolean
  exporting?: boolean
  lockOwner?: boolean // 详情页里已固定归属，不显示智能体 / 工作流下拉
}

// 与后端 q 的 max_length 一致：超长不进 URL，免得列表请求被 422、弹出英文校验文案
const KEYWORD_MAX_LENGTH = 200

interface Option { value: string; label: string }

// 可搜索单选：智能体 / 工作流可能有上百条，shadcn Select 没有内置搜索，这里用 Popover + 输入框自己拼一个。
// error 是选项加载失败的文案：必须显示出来，否则下拉里只有"没有匹配项"，
// 用户分不清"系统里一个都没有"还是"列表没取到"（与 Schedules 页工作流下拉同一口径）
function SearchSelect({ value, onChange, placeholder, options, width, error }: {
  value?: string
  onChange: (v?: string) => void
  placeholder: string
  options: Option[]
  width: number
  error?: string | null
}) {
  const [open, setOpen] = useState(false)
  const [q, setQ] = useState('')
  const current = options.find((o) => o.value === value)
  const keyword = q.trim().toLowerCase()
  const shown = keyword ? options.filter((o) => o.label.toLowerCase().includes(keyword)) : options
  const pick = (v?: string) => { onChange(v); setOpen(false); setQ('') }

  return (
    <Popover open={open} onOpenChange={(next) => { setOpen(next); if (!next) setQ('') }}>
      <PopoverTrigger asChild>
        <FilterTrigger style={{ width }} muted={!current} aria-label={placeholder} suffix={<ChevronDown className="size-3.5 opacity-60" />}>
          {current?.label ?? placeholder}
        </FilterTrigger>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-[240px] p-2">
        <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="搜索名称" className="h-8 text-[13px]" />
        {/* 限高 + flex-col 时子项默认 flex-shrink:1，会被压扁（15 项从 32px 压到 16px、文字被裁掉）；
            列表要么滚要么整项显示，所以子项一律 shrink-0 */}
        <div className="mt-1.5 flex max-h-[260px] flex-col gap-0.5 overflow-y-auto [&>*]:shrink-0">
          <button
            type="button"
            onClick={() => pick(undefined)}
            className="rounded-md px-2 py-1.5 text-left text-[13px] text-muted-foreground hover:bg-accent hover:text-foreground"
          >
            全部{placeholder}
          </button>
          {error && <span className="px-2 py-2 text-center text-[12.5px] text-destructive">{error}</span>}
          {!error && shown.length === 0 && <span className="px-2 py-3 text-center text-[12.5px] text-muted-foreground">没有匹配项</span>}
          {shown.map((o) => (
            <button
              key={o.value}
              type="button"
              onClick={() => pick(o.value)}
              className={`truncate rounded-md px-2 py-1.5 text-left text-[13px] hover:bg-accent hover:text-foreground ${o.value === value ? 'bg-accent text-foreground' : 'text-foreground'}`}
            >
              {o.label}
            </button>
          ))}
        </div>
      </PopoverContent>
    </Popover>
  )
}

export default function RunFilters({ values, onChange, onReset, onRefresh, onExport, loading, exporting, lockOwner = false }: Props) {
  // 下拉选项各取前 100 条（docs/07 第 7 节）；取不到不阻塞筛选，但要在下拉里说明，不能静默成"一个都没有"
  const agents = useAsyncData(
    async () => (await listAgents(OPTIONS_PAGE)).items.map((a) => ({ value: String(a.id), label: a.name })),
    [], { auto: !lockOwner, errorText: '加载智能体列表失败' },
  )
  const workflows = useAsyncData(
    async () => (await listWorkflows(OPTIONS_PAGE)).items.map((w) => ({ value: String(w.id), label: w.name })),
    [], { auto: !lockOwner, errorText: '加载工作流列表失败' },
  )
  // API Key 下拉只取第一页（docs/07 第 7 节）；developer 拿到的就是本人的 Key（服务端行级过滤）
  const apiKeys = useAsyncData(
    async () => (await listApiKeys(OPTIONS_PAGE)).items.map((k) => ({ value: String(k.id), label: `${k.name}（${k.key_prefix}…）` })),
    [], { errorText: '加载 API Key 列表失败' },
  )

  // 关键词在本地输入、300ms 防抖后才写进筛选。没有时间区间时不写：后端对 q 无区间一律 400，
  // 与其让列表闪一次错误，不如先在输入框旁提示"先选区间"（docs/15 OP-09b）。
  const [keyword, setKeyword] = useState(values.q ?? '')
  const [keywordError, setKeywordError] = useState(false)
  const hasRange = Boolean(values.started_from && values.started_to)
  useEffect(() => { setKeyword(values.q ?? '') }, [values.q])
  useEffect(() => {
    const handle = setTimeout(() => {
      const next = keyword.trim() || undefined
      if ((next ?? '') === (values.q ?? '')) return
      if (next && !hasRange) { setKeywordError(true); return }
      setKeywordError(false)
      onChange({ q: next })
    }, 300)
    return () => clearTimeout(handle)
    // values.q 也要在依赖里：URL 里的 q 被别处改了（区间清空连带清 q、浏览器后退）时，排队中的定时器不能拿旧值比较
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [keyword, hasRange, values.q])

  // 重置要连本地输入框一起清：只有输入、还没写进 URL 的关键词（没选区间时）不会随 values.q 的变化被清掉
  const reset = () => {
    setKeyword('')
    setKeywordError(false)
    onReset()
  }

  const changeRange = (range?: [string, string]) => {
    const patch: Partial<RunFilterValues> = { started_from: range?.[0], started_to: range?.[1] }
    const pending = keyword.trim() || undefined
    if (range?.[0] && range?.[1]) {
      // 先输入关键词再选区间：区间一选好就把待提交的关键词一起带上，不用再敲一次
      if (pending) { patch.q = pending; setKeywordError(false) }
    } else if (values.q) {
      // q 依赖区间，清掉区间必须同时清掉 q，否则下一次列表请求会被后端 400
      patch.q = undefined
    }
    onChange(patch)
  }

  return (
    <FilterBar onReset={reset} onRefresh={onRefresh} onExport={onExport} loading={loading} exporting={exporting}
      activeCount={Object.values(values).filter(Boolean).length}>
      <Select value={values.run_type ?? 'all'} onValueChange={(v) => onChange({ run_type: v === 'all' ? undefined : v })}>
        <SelectTrigger size="sm" className="w-[110px] text-[13px]" aria-label="类型"><SelectValue placeholder="类型" /></SelectTrigger>
        <SelectContent>
          <SelectItem value="all">全部类型</SelectItem>
          {statusOptions('runType').map((o) => <SelectItem key={o.value} value={o.value}>{o.label}</SelectItem>)}
        </SelectContent>
      </Select>

      <Select value={values.status ?? 'all'} onValueChange={(v) => onChange({ status: v === 'all' ? undefined : v })}>
        <SelectTrigger size="sm" className="w-[120px] text-[13px]" aria-label="状态"><SelectValue placeholder="状态" /></SelectTrigger>
        <SelectContent>
          <SelectItem value="all">全部状态</SelectItem>
          {statusOptions('run').map((o) => <SelectItem key={o.value} value={o.value}>{o.label}</SelectItem>)}
        </SelectContent>
      </Select>

      <Select value={values.source ?? 'all'} onValueChange={(v) => onChange({ source: v === 'all' ? undefined : v })}>
        <SelectTrigger size="sm" className="w-[120px] text-[13px]" aria-label="触发来源"><SelectValue placeholder="触发来源" /></SelectTrigger>
        <SelectContent>
          <SelectItem value="all">全部来源</SelectItem>
          {statusOptions('runSource').map((o) => <SelectItem key={o.value} value={o.value}>{o.label}</SelectItem>)}
        </SelectContent>
      </Select>

      <Select value={values.api_key_id ?? 'all'} onValueChange={(v) => onChange({ api_key_id: v === 'all' ? undefined : v })}>
        <SelectTrigger size="sm" className="w-[150px] text-[13px]" aria-label="API Key"><SelectValue placeholder="API Key" /></SelectTrigger>
        <SelectContent>
          <SelectItem value="all">全部 API Key</SelectItem>
          {apiKeys.error && <SelectItem value="__api_key_error" disabled>{apiKeys.error}</SelectItem>}
          {(apiKeys.data ?? []).map((o) => <SelectItem key={o.value} value={o.value}>{o.label}</SelectItem>)}
        </SelectContent>
      </Select>

      {!lockOwner && <SearchSelect value={values.agent_id} onChange={(v) => onChange({ agent_id: v })} placeholder="智能体" options={agents.data ?? []} error={agents.error} width={160} />}
      {!lockOwner && <SearchSelect value={values.workflow_id} onChange={(v) => onChange({ workflow_id: v })} placeholder="工作流" options={workflows.data ?? []} error={workflows.error} width={160} />}

      {values.model_id && (
        <span className="inline-flex h-8 items-center gap-1 rounded-lg border border-border bg-secondary px-2 text-[12.5px] text-foreground">
          模型 #{values.model_id}
          <button type="button" aria-label="移除模型筛选" onClick={() => onChange({ model_id: undefined })} className="rounded p-0.5 text-muted-foreground hover:text-foreground">
            <X className="size-3.5" />
          </button>
        </span>
      )}

      <div style={{ maxWidth: 220, flex: '1 1 auto', minWidth: 0 }}>
        <Input
          value={keyword}
          onChange={(e) => setKeyword(e.target.value)}
          maxLength={KEYWORD_MAX_LENGTH}
          placeholder="搜索问题 / 回答 / 错误"
          aria-label="关键词"
          className="h-8 text-[13px]"
        />
      </div>
      {keywordError && (
        <span role="alert" className="text-[12px] text-destructive">关键词检索需要先选择时间区间（≤90 天）</span>
      )}

      <DateRangeFilter
        value={values.started_from && values.started_to ? [values.started_from, values.started_to] : null}
        onChange={changeRange}
      />
    </FilterBar>
  )
}
