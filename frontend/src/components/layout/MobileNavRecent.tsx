import { useLocation } from 'react-router-dom'
import { Skeleton } from '@/components/shadcn/skeleton'
import type { ConversationRow } from '../../api'
import { useConversations } from '../../hooks/useConversations'
import { fromNow } from '../../utils/time'
import SearchInput from '../common/SearchInput'
import { conversationPath } from '../chat/conversationPath'

// 手机导航抽屉的会话区：搜索框 + 最近对话。不分类型（模型 / 智能体 / 工作流）按最近活跃排序，
// 点一条直接回到它所在的对话页。手机上这里是找会话的唯一入口（对话页头部不再放"会话"按钮，2026-12-14 起）。
// 抽屉内容只在打开时挂载（Radix 关闭即卸载），每次打开都会拉一次最新列表，不需要额外的刷新逻辑。
// 自身是一个纵向 flex 区：搜索框与标题钉住，只有列表滚动。
interface Props {
  onOpen: (path: string) => void
}

// 归属对象名缺失时（理论上对象删除会级联删会话，这里只是兜底）用类型名占位，不留一个空的副标题
const KIND_LABEL: Record<ConversationRow['kind'], string> = { model: '模型', agent: '智能体', workflow: '工作流' }

export default function MobileNavRecent({ onOpen }: Props) {
  const location = useLocation()
  const list = useConversations({})
  // 当前正在看的会话：ID 一律按字符串比较（docs/07 第 10 节）
  const currentId = new URLSearchParams(location.search).get('conversation')

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="shrink-0 px-3 pt-2">
        {/* 服务端按标题模糊匹配（/conversations 的 q），300ms 防抖 */}
        <SearchInput block size="md" value={list.q} onChange={list.setQ} placeholder="搜索对话" />
      </div>
      <div className="shrink-0 px-6 pb-1 pt-3 text-[12px] font-medium tracking-wide" style={{ color: 'var(--fg-subtle)' }}>
        {list.q ? '搜索结果' : '最近对话'}
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-3 pb-3">
        <RecentBody list={list} currentId={currentId} onOpen={onOpen} />
      </div>
    </div>
  )
}

function RecentBody({ list, currentId, onOpen }: {
  list: ReturnType<typeof useConversations>
  currentId: string | null
  onOpen: (path: string) => void
}) {
  const { conversations, total, loading, error, q } = list

  // 加载 / 错误 / 空 三态互斥，且都只在"还没有任何数据"时占位；已有数据时加载更多失败只在列表末尾提示
  if (conversations.length === 0) {
    if (loading) {
      return (
        <div className="flex flex-col gap-3 px-3 py-2" aria-busy="true" aria-label="正在加载对话">
          {[0, 1, 2, 3].map((i) => (
            <div key={i} className="flex flex-col gap-1.5">
              <Skeleton className="h-4" style={{ width: i % 2 ? '62%' : '80%' }} />
              <Skeleton className="h-3 w-24" />
            </div>
          ))}
        </div>
      )
    }
    if (error) {
      return (
        <div className="flex flex-col items-start gap-2 px-3 py-2 text-[13px]" style={{ color: 'var(--fg-muted)' }}>
          <span>{error}</span>
          <RetryButton onClick={list.reload} />
        </div>
      )
    }
    return (
      <p className="m-0 px-3 py-2 text-[13px] leading-relaxed" style={{ color: 'var(--fg-subtle)' }}>
        {q ? `没有标题包含「${q}」的对话。` : '还没有对话。点上面的「新对话」开始第一段。'}
      </p>
    )
  }

  return (
    <div className="flex flex-col gap-0.5">
      {conversations.map((c) => {
        const path = conversationPath(c)
        const active = currentId === String(c.id)
        return (
          <button
            key={c.id}
            type="button"
            disabled={!path}
            onClick={() => { if (path) onOpen(path) }}
            aria-current={active ? 'page' : undefined}
            className="flex min-h-[52px] w-full flex-col justify-center gap-0.5 rounded-xl px-3 py-1.5 text-left outline-none transition-colors active:bg-accent focus-visible:ring-[3px] focus-visible:ring-ring/50 disabled:opacity-50"
            // 非当前项不写底色：留给 active:bg-accent 做按下反馈（行内样式会压住它）
            style={{ background: active ? 'color-mix(in srgb, var(--accent) 10%, transparent)' : undefined }}
          >
            <span
              className="truncate text-[14.5px] leading-snug"
              style={{ color: active ? 'var(--accent)' : 'var(--fg)', fontWeight: active ? 600 : 400 }}
            >
              {c.title || '未命名会话'}
            </span>
            <span className="truncate text-[12px]" style={{ color: 'var(--fg-subtle)' }}>
              {c.target_name || KIND_LABEL[c.kind]} · {fromNow(c.updated_at)}
            </span>
          </button>
        )
      })}

      {error ? (
        <div className="flex items-center gap-2 px-3 py-2 text-[12.5px]" style={{ color: 'var(--fg-muted)' }}>
          <span className="min-w-0 flex-1 truncate">{error}</span>
          <RetryButton onClick={list.loadMore} />
        </div>
      ) : conversations.length < total && (
        <button
          type="button"
          onClick={list.loadMore}
          disabled={loading}
          className="mt-1 flex h-11 items-center justify-center rounded-xl text-[13px] outline-none transition-colors active:bg-accent focus-visible:ring-[3px] focus-visible:ring-ring/50 disabled:opacity-50"
          style={{ color: 'var(--fg-muted)' }}
        >
          {loading ? '加载中…' : '加载更多'}
        </button>
      )}
    </div>
  )
}

function RetryButton({ onClick }: { onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="inline-flex h-9 shrink-0 items-center rounded-full px-3.5 text-[13px] font-medium outline-none transition-opacity active:opacity-70 focus-visible:ring-[3px] focus-visible:ring-ring/50"
      style={{ color: 'var(--accent)', background: 'color-mix(in srgb, var(--accent) 10%, transparent)' }}
    >
      重试
    </button>
  )
}
