import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { ArrowRight, Bot, Search } from 'lucide-react'
import { useAvailableAgents } from '../../hooks/useAvailableAgents'
import EmptyState from '../../components/common/EmptyState'
import { Skeleton } from '@/components/shadcn/skeleton'

// 调用者的对话入口：先选一个可对话的智能体，再进它的专属对话页。
// 调用者没有 /agents 管理权限，这里只消费 GET /agents/available（任何登录角色都能取）。
export default function CallerAgentPicker() {
  const navigate = useNavigate()
  const { agents, loaded, remote, onSearch } = useAvailableAgents()
  const [keyword, setKeyword] = useState('')
  // 本地模式自己过滤；超过一页时 search 已经交给服务端，结果不再二次筛
  const shown = remote ? agents : agents.filter((a) => a.name.toLowerCase().includes(keyword.trim().toLowerCase()))

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-auto">
      <div className="mx-auto w-full max-w-[760px] px-4 py-10">
        <h1 className="m-0 text-[22px] font-semibold" style={{ color: 'var(--fg)' }}>选择一个智能体开始对话</h1>
        <p className="m-0 mt-2 text-[13.5px]" style={{ color: 'var(--fg-muted)' }}>
          这里只显示已发布、当前可用的智能体；每个智能体的能力与知识范围由管理员配置。
        </p>

        <div className="relative mt-6">
          <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2" style={{ color: 'var(--fg-subtle)' }} aria-hidden="true" />
          <input
            value={keyword}
            onChange={(e) => { setKeyword(e.target.value); onSearch(e.target.value) }}
            placeholder="搜索智能体名称"
            aria-label="搜索智能体名称"
            className="h-10 w-full rounded-xl pl-9 pr-3 text-[13.5px] outline-none transition-colors focus:border-[var(--accent)]"
            style={{ background: 'var(--bg-elev)', border: '1px solid var(--border)', color: 'var(--fg)' }}
          />
        </div>

        <div className="mt-4 grid gap-2 sm:grid-cols-2">
          {!loaded && [0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-[92px] rounded-xl" />)}
          {loaded && shown.map((a) => (
            <button
              key={a.id}
              type="button"
              onClick={() => navigate(`/agents/${a.id}/chat`)}
              className="group flex items-start gap-3 rounded-xl p-3.5 text-left transition-all duration-150 hover:-translate-y-0.5"
              style={{ background: 'var(--bg-elev)', border: '1px solid var(--border)' }}
            >
              <span
                className="flex size-9 shrink-0 items-center justify-center rounded-[11px]"
                style={{ background: 'var(--accent-soft)', color: 'var(--accent)' }}
                aria-hidden="true"
              >
                <Bot className="size-4" />
              </span>
              <span className="min-w-0 flex-1">
                <span className="flex items-center gap-1.5 text-[13.5px] font-semibold" style={{ color: 'var(--fg)' }}>
                  <span className="truncate">{a.name}</span>
                  <ArrowRight className="size-3.5 shrink-0 opacity-0 transition-opacity group-hover:opacity-100" aria-hidden="true" />
                </span>
                <span className="mt-1 line-clamp-2 block text-[12.5px] leading-relaxed" style={{ color: 'var(--fg-muted)' }}>
                  {a.description || '没有简介'}
                </span>
              </span>
            </button>
          ))}
        </div>

        {loaded && shown.length === 0 && (
          <div className="mt-4">
            <EmptyState description={keyword ? '没有匹配的智能体，换个关键词试试' : '管理员还没有发布可用的智能体；发布后会出现在这里'} />
          </div>
        )}
      </div>
    </div>
  )
}
