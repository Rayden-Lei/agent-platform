import { useMemo, useState } from 'react'
import { toast } from 'sonner'
import { Cpu } from 'lucide-react'
import { Link } from 'react-router-dom'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/shadcn/select'
import {
  getLlmCall, getLlmCallStats, listLlmCalls,
  type LlmCallDetail, type LlmCallRow, type LlmCallStats,
} from '../api'
import { usePagedList } from '../hooks/usePagedList'
import { useQueryState } from '../hooks/useQueryState'
import { useAsyncData } from '../hooks/useAsyncData'
import ListPage from '../components/layout/ListPage'
import PageHeader from '../components/layout/PageHeader'
import FilterBar from '../components/layout/FilterBar'
import ContentHidden from '../components/common/ContentHidden'
import SearchInput from '../components/common/SearchInput'
import EmptyState from '../components/common/EmptyState'
import DataTable from '../components/table/DataTable'
import Drawer from '../components/ui/Drawer'
import Button from '../components/ui/Button'
import Badge from '../components/ui/Badge'
import { InfoItem, InfoList } from '../components/ui/InfoList'
import TimeCell from '../components/common/TimeCell'
import type { DataColumn } from '../components/table/DataTable'
import { CodeCell, StackCell } from '../components/table/cells'
import { LLM_PURPOSE_LABEL } from '../constants/llmPurpose'
import { errorText } from '../utils/errors'
import { formatDuration } from '../utils/time'

type Filters = { q?: string; status?: string; purpose?: string }
const DEFAULTS: Filters = { q: undefined, status: undefined, purpose: undefined }

// 模型调用日志：每次请求的**完整报文**。
// 为什么需要它：调用链只记"回答多少字、用了哪些工具"，排查"模型为什么这么答"
// "为什么没调工具""上游到底返回了什么"时全都看不到 —— 只有原始报文能回答。
// 打码口径：只有凭据打码，地址、请求体、响应体、错误原文全部原样保留。
export default function LlmLogs() {
  const [filters, setFilters, resetFilters] = useQueryState(DEFAULTS)
  // 统计取不到时页头要能说明：原来静默置 null，页头直接不显示这一行，
  // 用户分不清"今天没有调用"和"统计没取到"
  const stats = useAsyncData<LlmCallStats>(getLlmCallStats, [], { errorText: '加载调用统计失败' })
  const [current, setCurrent] = useState<LlmCallDetail | null>(null)
  const [loadingDetail, setLoadingDetail] = useState(false)

  const empty = <EmptyState description="还没有模型调用记录。发起一次对话或测试一次模型连通性后，这里会记录完整的请求与响应报文。" />
  const list = usePagedList<LlmCallRow>(listLlmCalls, { filters, emptyText: empty, syncUrl: true })

  const open = async (r: LlmCallRow) => {
    setLoadingDetail(true)
    try { setCurrent(await getLlmCall(r.id)) } catch (e) { toast.error(errorText(e, '加载详情失败')) } finally { setLoadingDetail(false) }
  }

  const columns = useMemo<DataColumn<LlmCallRow>[]>(() => [
    {
      key: 'model_name', header: '模型', minWidth: 180, primary: true,
      cell: (r) => <StackCell sub={LLM_PURPOSE_LABEL[r.purpose] || r.purpose}><span className="font-medium" title={r.model_name}>{r.model_name || '-'}</span></StackCell>,
    },
    {
      key: 'status', header: '状态', width: 110,
      cell: (r) => (
        <span className="inline-flex items-center gap-1">
          <Badge tone={r.status === 'success' ? 'success' : 'danger'}>{r.status === 'success' ? (r.http_status || 'OK') : (r.http_status || '失败')}</Badge>
          {r.truncated && <Badge tone="neutral">已截断</Badge>}
        </span>
      ),
    },
    { key: 'url', header: '地址', minWidth: 220, hideOnMobile: true, cell: (r) => <CodeCell value={r.url} /> },
    {
      key: 'tools', header: '工具', width: 100, hideOnMobile: true,
      cell: (r) => {
        const called = r.called_tools.filter(Boolean)
        if (!called.length) return <span className="text-muted-foreground">{r.tool_names.length ? `可用 ${r.tool_names.length} 个` : '无'}</span>
        return <span title={called.join('、')}>调用 {called.length} 个</span>
      },
    },
    {
      key: 'tokens', header: '输入 / 输出', width: 120, align: 'right',
      cell: (r) => <span className="tabular-nums">{r.prompt_tokens.toLocaleString()} / {r.completion_tokens.toLocaleString()}</span>,
    },
    {
      key: 'duration_ms', header: '耗时', width: 104, align: 'right', sortable: true,
      cell: (r) => <StackCell sub={r.first_token_ms != null ? `首字 ${formatDuration(r.first_token_ms)}` : undefined}><span className="tabular-nums">{formatDuration(r.duration_ms)}</span></StackCell>,
    },
    { key: 'started_at', header: '时间', width: 164, sortable: true, cell: (r) => <span className="tabular-nums"><TimeCell value={r.started_at} /></span> },
    {
      key: 'op', header: '', width: 70, align: 'right', pinRight: true,
      cell: (r) => <Button size="sm" variant="ghost" onClick={() => open(r)}>详情</Button>,
    },
  ], [])

  return (
    <ListPage
      header={
        <PageHeader
          icon={<Cpu />}
          title="模型调用日志"
          description="每次模型调用的完整报文：请求地址、messages 全文、工具定义、响应原文、思考过程、用量与耗时。凭据已打码，其余原样保存。"
          extra={stats.error ? (
            <span className="text-[12.5px] text-destructive">{stats.error}（点筛选条的刷新重试）</span>
          ) : stats.data && (
            <span className="text-[12.5px] text-muted-foreground">
              共 {stats.data.total} 次 · 今日 {stats.data.today} 次{stats.data.failed > 0 && <span className="ml-1 text-destructive">失败 {stats.data.failed}</span>}
              {!stats.data.enabled && <span className="ml-2 text-destructive">日志已关闭（LLM_LOG_ENABLED=false）</span>}
            </span>
          )}
        />
      }
      filters={
        <FilterBar onReset={resetFilters} onRefresh={() => { list.reload(); stats.reload(true) }} loading={list.loading}
          activeCount={Object.values(filters).filter(Boolean).length}>
          <SearchInput value={filters.q} onChange={(q) => setFilters({ q })} placeholder="搜索地址 / 模型 / 错误" />
          <Select value={filters.status ?? 'all'} onValueChange={(v) => setFilters({ status: v === 'all' ? undefined : v })}>
            <SelectTrigger size="sm" className="h-8 w-[100px] text-[13px]" aria-label="状态"><SelectValue placeholder="状态" /></SelectTrigger>
            <SelectContent>
              <SelectItem value="all">全部状态</SelectItem>
              <SelectItem value="success">成功</SelectItem>
              <SelectItem value="error">失败</SelectItem>
            </SelectContent>
          </Select>
          <Select value={filters.purpose ?? 'all'} onValueChange={(v) => setFilters({ purpose: v === 'all' ? undefined : v })}>
            <SelectTrigger size="sm" className="h-8 w-[110px] text-[13px]" aria-label="用途"><SelectValue placeholder="用途" /></SelectTrigger>
            <SelectContent>
              <SelectItem value="all">全部用途</SelectItem>
              {Object.entries(LLM_PURPOSE_LABEL).map(([k, v]) => <SelectItem key={k} value={k}>{v}</SelectItem>)}
            </SelectContent>
          </Select>
        </FilterBar>
      }
    >
      <DataTable
        columns={columns}
        rows={list.items}
        rowKey={(r) => r.id}
        loading={list.loading || loadingDetail}
        error={list.error}
        empty={empty}
        onRetry={list.reload}
        page={list.page}
        pageSize={list.pageSize}
        total={list.total}
        onPageChange={list.load}
        sort={list.sort}
        onSortChange={list.setSort}
      />
      <CallDetailDrawer call={current} onClose={() => setCurrent(null)} />
    </ListPage>
  )
}

// 详情：四段 —— 概览、请求体、响应原文、工具。默认展开概览，报文折叠（可能几十 KB）
function CallDetailDrawer({ call, onClose }: { call: LlmCallDetail | null; onClose: () => void }) {
  if (!call) return null
  const messages = ((call.request_body?.messages as { role?: string; content?: unknown }[] | undefined) || [])
  return (
    <Drawer open={!!call} onClose={onClose} width={960}
      title={`调用 #${call.id} · ${call.model_name || '未知模型'}`}
      description={LLM_PURPOSE_LABEL[call.purpose] || call.purpose}
    >
      <div className="flex flex-col gap-4">
        <InfoList cols={3}>
          <InfoItem label="结果">
            <span className="inline-flex flex-wrap items-center gap-1.5">
              <Badge tone={call.status === 'success' ? 'success' : 'danger'}>{call.status === 'success' ? '成功' : '失败'}</Badge>
              {call.http_status != null && <span className="text-[12px] text-muted-foreground">HTTP {call.http_status}</span>}
              {call.truncated && <Badge tone="danger">报文已截断</Badge>}
            </span>
          </InfoItem>
          <InfoItem label="首字">{formatDuration(call.first_token_ms)}</InfoItem>
          <InfoItem label="总耗时">{formatDuration(call.duration_ms)}</InfoItem>
          <InfoItem label="输入 / 输出 Token">{call.prompt_tokens.toLocaleString()} / {call.completion_tokens.toLocaleString()}</InfoItem>
          <InfoItem label="运行记录">{call.run_id != null ? <Link to={`/runs/${call.run_id}`} className="text-primary hover:underline">#{call.run_id}</Link> : '-'}</InfoItem>
          <InfoItem label="地址" wide><code className="font-mono text-[12px] break-all">{call.url || '-'}</code></InfoItem>
        </InfoList>

        {call.error && (
          <div className="rounded-lg border border-border px-3 py-2">
            <span className="text-[12px] font-medium text-destructive">错误原文</span>
            <pre className="m-0 mt-1 whitespace-pre-wrap break-words text-[12px] leading-relaxed" style={{ fontFamily: '"SF Mono",Consolas,monospace' }}>{call.error}</pre>
          </div>
        )}

        {call.content_hidden && <ContentHidden />}

        {call.reasoning_text && (
          <Block title={`思考过程（${call.reasoning_text.length} 字）`} text={call.reasoning_text} />
        )}

        {call.response_text && (
          <Block title={`回答正文（${call.response_text.length} 字）`} text={call.response_text} defaultOpen />
        )}

        {messages.length > 0 && (
          <div className="flex flex-col gap-1.5">
            <span className="text-[12px] font-medium text-muted-foreground">请求消息（{messages.length} 条，实际发给上游的内容）</span>
            <div className="flex flex-col gap-1.5">
              {messages.map((m, i) => (
                <div key={i} className="rounded-lg border border-border px-3 py-2">
                  <span className="text-[11.5px] font-medium text-muted-foreground">{m.role || '-'}</span>
                  <pre className="m-0 mt-1 max-h-[220px] overflow-auto whitespace-pre-wrap break-words text-[12px] leading-relaxed" style={{ fontFamily: '"SF Mono",Consolas,monospace' }}>
                    {typeof m.content === 'string' ? m.content : JSON.stringify(m.content, null, 2)}
                  </pre>
                </div>
              ))}
            </div>
          </div>
        )}

        {call.tools_offered.length > 0 && (
          <div className="flex flex-col gap-1.5">
            <span className="text-[12px] font-medium text-muted-foreground">发给模型的工具（{call.tools_offered.length} 个）</span>
            <ul className="m-0 flex list-none flex-col gap-1 rounded-lg border border-border p-1.5">
              {call.tools_offered.map((t) => (
                <li key={t.name} className="flex flex-col gap-0.5 px-1 py-0.5">
                  <code className="text-[12.5px]" style={{ fontFamily: '"SF Mono",Consolas,monospace' }}>{t.name}</code>
                  {t.description && <span className="text-[11.5px] text-muted-foreground">{t.description}</span>}
                </li>
              ))}
            </ul>
          </div>
        )}

        {call.tool_calls.length > 0 && (
          <div className="flex flex-col gap-1.5">
            <span className="text-[12px] font-medium text-muted-foreground">模型实际调用（{call.tool_calls.length} 次）</span>
            <pre className="m-0 overflow-auto whitespace-pre-wrap break-words rounded-lg border border-border px-3 py-2 text-[12px]" style={{ fontFamily: '"SF Mono",Consolas,monospace' }}>
              {JSON.stringify(call.tool_calls, null, 2)}
            </pre>
          </div>
        )}

        {call.request_body && <Block title="请求体原文（含全部参数）" text={JSON.stringify(call.request_body, null, 2)} />}
        {call.response_body && <Block title={`响应原文（${call.response_body.length} 字符，流式为 SSE 帧）`} text={call.response_body} />}
      </div>
    </Drawer>
  )
}

function Block({ title, text, defaultOpen = false }: { title: string; text: string; defaultOpen?: boolean }) {
  const [open, setOpen] = useState(defaultOpen)
  return (
    <div className="flex flex-col gap-1">
      <button type="button" onClick={() => setOpen((v) => !v)}
        className="flex items-center gap-1.5 self-start text-[12px] font-medium text-muted-foreground hover:text-foreground">
        {open ? '▾' : '▸'} {title}
      </button>
      {open && (
        <pre className="m-0 max-h-[420px] overflow-auto whitespace-pre-wrap break-words rounded-lg border border-border px-3 py-2 text-[12px] leading-relaxed" style={{ fontFamily: '"SF Mono",Consolas,monospace' }}>
          {text}
        </pre>
      )}
    </div>
  )
}