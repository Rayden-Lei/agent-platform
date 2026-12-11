import { useMemo, useState, type ReactNode } from 'react'
import type { BatchResult, ConversationRow } from '../../api'
import InlineConfirm from '../ui/InlineConfirm'
import ConversationItem from './ConversationItem'

// 会话列表：搜索 + 新建 + 置顶 / 按更新时间分组；当前会话高亮。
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
}

export default function ConversationList({
  conversations, total, currentId, q, onSearch, onSelect, onNew, onLoadMore, onDelete,
  onRename, onTogglePin, onExport, onBatchDelete, agentSelector, error, loading, onRetry,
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
    <div className="flex flex-col h-full min-h-0 gap-2.5">
      {agentSelector}

      <div className="flex items-center gap-1.5">
        <input
          value={keyword}
          onChange={(e) => setKeyword(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter') onSearch(keyword || undefined) }}
          placeholder="搜索会话…"
          className="flex-1 min-w-0 h-8 px-2.5 rounded-lg text-[12.5px] outline-none"
          style={{ background: 'var(--bg-soft-2)', border: '1px solid var(--border)', color: 'var(--fg)' }}
        />
        {onBatchDelete && (
          <button
            type="button"
            onClick={() => (batchMode ? exitBatch() : setBatchMode(true))}
            className="h-8 px-2 rounded-lg text-[12px] shrink-0"
            style={{ background: 'var(--bg-soft-2)', color: 'var(--fg-muted)', border: '1px solid var(--border)' }}
          >
            {batchMode ? '完成' : '批量'}
          </button>
        )}
        <button
          type="button"
          onClick={onNew}
          title="新建会话"
          aria-label="新建会话"
          className="w-8 h-8 rounded-lg flex items-center justify-center shrink-0"
          style={{ background: 'var(--accent)', color: 'var(--accent-fg)' }}
        >
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round"><path d="M12 5v14M5 12h14" /></svg>
        </button>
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

      <div className="flex-1 overflow-y-auto flex flex-col gap-0.5 min-h-0">
        {/* 三态互斥：错误 > 加载中 > 空。错误优先，否则接口挂了会被误读成"没有会话" */}
        {error ? (
          <div className="py-6 px-2 text-center">
            <p className="m-0 text-[12.5px]" style={{ color: 'var(--danger, #d4380d)' }}>{error}</p>
            {onRetry && (
              <button type="button" onClick={onRetry} className="mt-1.5 text-[12px] underline" style={{ color: 'var(--accent)' }}>
                重试
              </button>
            )}
          </div>
        ) : loading && conversations.length === 0 ? (
          <div className="text-[12.5px] py-6 text-center" style={{ color: 'var(--fg-subtle)' }}>加载中…</div>
        ) : conversations.length === 0 ? (
          <div className="text-[12.5px] py-6 text-center" style={{ color: 'var(--fg-subtle)' }}>还没有会话</div>
        ) : null}
        {groupedConversations.map((group) => (
          <div key={group.label} className="flex flex-col gap-0.5">
            <div className="px-2.5 pb-1 pt-2 text-[11px] font-medium" style={{ color: 'var(--fg-subtle)' }}>{group.label}</div>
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
          <button type="button" onClick={onLoadMore} className="text-[12px] py-2 rounded-lg" style={{ color: 'var(--accent)' }}>
            加载更多（{conversations.length}/{total}）
          </button>
        )}
      </div>
    </div>
  )
}
