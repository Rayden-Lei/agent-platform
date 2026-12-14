import { useMemo, useState, type ReactNode } from 'react'
import { ListChecks, Plus, Search } from 'lucide-react'
import type { BatchResult, ConversationRow } from '../../api'
import InlineConfirm from '../ui/InlineConfirm'
import ConversationItem from './ConversationItem'

// 会话列表：新建 + 搜索 + 置顶 / 按更新时间分组；当前会话高亮。
// 会话管理（docs/15 CH-11）是可选能力：对话页传 onRename / onTogglePin / onExport / onBatchDelete，
// 分享访客页与装配页调试不传，渲染结果与改造前完全一样。
// 会话按最后活跃日期分组：列表里不再是一整列没有节奏的时间项。
function dateGroup(iso: string): string {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return '更早'
  const now = new Date()
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime()
  const day = new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime()
  const diff = Math.floor((today - day) / 86_400_000)
  if (diff <= 0) return '今天'
  if (diff === 1) return '昨天'
  if (diff < 7) return '近 7 天'
  return '更早'
}

interface Props {
  conversations: ConversationRow[]
  total: number
  currentId: number | null
  q?: string
  onSearch: (q?: string) => void
  onSelect: (id: number) => void
  onNew: () => void
  onLoadMore: () => void
  onDelete: (id: number) => void
  onRename?: (id: number, title: string) => Promise<boolean>
  onTogglePin?: (id: number, pinned: boolean) => void
  onExport?: (conversation: ConversationRow, format: 'markdown' | 'json') => void
  onBatchDelete?: (ids: number[]) => Promise<BatchResult | void>
  agentSelector?: ReactNode
  /** 列表加载失败的原因。非空时显示错误态与重试入口，而不是"还没有会话"——
   *  接口 500 时显示空态会让用户以为历史会话被清空了（docs/07 第 3 节：三态互斥）。 */
  error?: string | null
  loading?: boolean
  onRetry?: () => void
  /** 没有会话时的文案（工作流运行页与对话页不同） */
  emptyText?: string
}

export default function ConversationList({
  conversations, total, currentId, q, onSearch, onSelect, onNew, onLoadMore, onDelete,
  onRename, onTogglePin, onExport, onBatchDelete, agentSelector, error, loading, onRetry, emptyText = '还没有会话',
}: Props) {
  const [keyword, setKeyword] = useState(q ?? '')
  const [batchMode, setBatchMode] = useState(false)
  const [selected, setSelected] = useState<Set<number>>(() => new Set())
  // 只认当前列表里还在的勾选：搜索或刷新后看不见的会话不能被"删除所选"一起带走（确认框只有数量，看不出是哪几条）
  const selectedIds = conversations.filter((c) => selected.has(c.id)).map((c) => c.id)
  // 全选只覆盖已加载的这几条（见下面的文案）：判断是否已全选也按已加载条数算
  const allSelected = conversations.length > 0 && selectedIds.length >= conversations.length
  const groupedConversations = useMemo(() => {
    const pinned = conversations.filter((c) => c.pinned)
    const groups: { label: string; items: ConversationRow[] }[] = []
    if (pinned.length > 0) groups.push({ label: '置顶', items: pinned })
    const rest = conversations.filter((c) => !c.pinned)
    for (const label of ['今天', '昨天', '近 7 天', '更早']) {
      const items = rest.filter((c) => dateGroup(c.updated_at) === label)
      if (items.length > 0) groups.push({ label, items })
    }
    return groups
  }, [conversations])

  const toggleSelect = (id: number) => setSelected((prev) => {
    const next = new Set(prev)
    if (next.has(id)) next.delete(id)
    else next.add(id)
    return next
  })
  const exitBatch = () => { setBatchMode(false); setSelected(new Set()) }
  const deleteSelected = async () => {
    if (!onBatchDelete || selectedIds.length === 0) return
    const result = await onBatchDelete(selectedIds)
    if (result) {
      // 部分失败时把失败的留在勾选里，用户可以重试；全成功直接退出批量模式
      const failedIds = new Set(result.failed.map((f) => f.id))
      setSelected(failedIds)
      if (failedIds.size === 0) exitBatch()
    } else {
      exitBatch()
    }
  }

  return (
    <div className="flex h-full min-h-0 flex-col gap-2">
      {agentSelector}

      {/* 新建会话：Codex 式的一行轻按钮，不用实色大色块抢走注意力 */}
      <button
        type="button"
        onClick={onNew}
        className="conv-new flex h-8 w-full shrink-0 items-center gap-2 rounded-lg px-2 text-[12.5px] font-medium transition-colors"
        style={{ color: 'var(--fg-muted)' }}
      >
        <Plus className="size-3.5 shrink-0" aria-hidden="true" />
        新对话
      </button>

      <div className="flex shrink-0 items-center gap-1.5">
        <div className="relative min-w-0 flex-1">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2" style={{ color: 'var(--fg-subtle)' }} aria-hidden="true" />
          <input
            value={keyword}
            onChange={(e) => setKeyword(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter') onSearch(keyword || undefined) }}
            placeholder="搜索会话"
            aria-label="搜索会话"
            className="h-8 w-full rounded-lg pl-8 pr-2 text-[12.5px] outline-none transition-colors focus:border-[var(--accent)]"
            style={{ background: 'var(--bg-elev)', border: '1px solid var(--border)', color: 'var(--fg)' }}
          />
        </div>
        {onBatchDelete && (
          <button
            type="button"
            onClick={() => (batchMode ? exitBatch() : setBatchMode(true))}
            title={batchMode ? '退出批量' : '批量管理'}
            aria-label={batchMode ? '退出批量' : '批量管理'}
            className="flex size-8 shrink-0 items-center justify-center rounded-lg transition-colors"
            style={{
              background: batchMode ? 'var(--accent-soft)' : 'var(--bg-elev)',
              border: '1px solid var(--border)',
              color: batchMode ? 'var(--accent)' : 'var(--fg-muted)',
            }}
          >
            <ListChecks className="size-3.5" aria-hidden="true" />
          </button>
        )}
      </div>

      {batchMode && onBatchDelete && (
        <div className="flex shrink-0 items-center justify-between text-[12px]" style={{ color: 'var(--fg-muted)' }}>
          {/* 列表是"加载更多"分页的，全选只能覆盖已加载的这几条 —— 文案要说清范围，免得以为把全部会话都选上了 */}
          <button
            type="button" style={{ color: 'var(--accent)' }}
            onClick={() => setSelected(allSelected ? new Set() : new Set(conversations.map((c) => c.id)))}
          >
            {allSelected ? '取消全选' : `全选已加载（${conversations.length}）`}
          </button>
          <InlineConfirm
            message={`删除选中的 ${selectedIds.length} 条会话？这些会话的全部消息与运行记录都会被删除。`}
            confirmLabel="删除" danger onConfirm={() => { void deleteSelected() }}
          >
            <button type="button" disabled={selectedIds.length === 0} className="disabled:opacity-50" style={{ color: 'var(--danger, #DC2626)' }}>
              删除所选（{selectedIds.length}）
            </button>
          </InlineConfirm>
        </div>
      )}

      <div className="min-h-0 flex-1 overflow-y-auto">
        {/* 三态互斥：错误 > 加载中 > 空。错误优先，否则接口挂了会被误读成"没有会话" */}
        {error ? (
          <div className="px-2 py-6 text-center">
            <p className="m-0 text-[12.5px]" style={{ color: 'var(--danger, #d4380d)' }}>{error}</p>
            {onRetry && (
              <button type="button" onClick={onRetry} className="mt-1.5 text-[12px] underline" style={{ color: 'var(--accent)' }}>
                重试
              </button>
            )}
          </div>
        ) : loading && conversations.length === 0 ? (
          <div className="py-6 text-center text-[12.5px]" style={{ color: 'var(--fg-subtle)' }}>加载中…</div>
        ) : conversations.length === 0 ? (
          <div className="px-2 py-6 text-center text-[12.5px]" style={{ color: 'var(--fg-subtle)' }}>{emptyText}</div>
        ) : null}

        {groupedConversations.map((group) => (
          <div key={group.label} className="flex flex-col">
            <div
              className="sticky top-0 z-[1] px-2 pb-1 pt-2 text-[11px] font-semibold tracking-[0.04em]"
              style={{ background: 'var(--bg-soft-2)', color: 'var(--fg-subtle)' }}
            >
              {group.label}
            </div>
            {group.items.map((c) => (
              <ConversationItem
                key={c.id}
                conversation={c}
                active={c.id === currentId}
                selected={selected.has(c.id)}
                batchMode={batchMode}
                onSelect={onSelect}
                onToggleSelect={toggleSelect}
                onDelete={onDelete}
                onRename={onRename}
                onTogglePin={onTogglePin}
                onExport={onExport}
              />
            ))}
          </div>
        ))}

        {conversations.length < total && (
          <button type="button" onClick={onLoadMore} className="w-full rounded-lg py-2 text-[12px]" style={{ color: 'var(--accent)' }}>
            加载更多（{conversations.length}/{total}）
          </button>
        )}
      </div>
    </div>
  )
}
