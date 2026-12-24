import { useState } from 'react'
import { MessageSquare, Plus, Network } from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import { useAuth } from '../store/auth'
import { getAgentUsage, getDailyRunStats, getModelUsage, getStatsOverview, listAvailableAgents, listConversations, OPTIONS_PAGE } from '../api'
import { useAsyncData } from '../hooks/useAsyncData'
import ErrorState from '../components/common/ErrorState'
import PageHeader from '../components/layout/PageHeader'
import Button from '../components/ui/Button'
import KpiCards from '../components/dashboard/KpiCards'
import TrendSection from '../components/dashboard/TrendSection'
import ConsumptionSection from '../components/dashboard/ConsumptionSection'
import TodoPanel from '../components/dashboard/TodoPanel'
import RecentRuns from '../components/dashboard/RecentRuns'
import ResourceSummary from '../components/dashboard/ResourceSummary'
import CallerHome from '../components/dashboard/CallerHome'
import AgentUsageCard from '../components/dashboard/AgentUsageCard'

// 工作台：今日指标（环比）→ 运行趋势 + 待处理 → 最近运行 + 智能体用量 → Token 消耗 → 资源概览。
// 每一行都是 2:1，左边看走势与明细、右边看要处理的和排行。
// 整页可滚是 docs/07 第 1 节的唯一例外；数据来自 /stats/overview、/stats/runs/daily、/stats/models、/stats/agents。
export default function Dashboard() {
  const { user } = useAuth()
  const navigate = useNavigate()
  const [days, setDays] = useState(7)
  const isManager = user?.role === 'admin' || user?.role === 'developer'
  // 运营统计只对 admin / developer 开放；调用者不请求（此前照样发 3 个 /stats 请求拿 403），改看可对话的智能体与最近会话
  const overview = useAsyncData(() => getStatsOverview(), [], { auto: isManager, errorText: '加载工作台概览失败' })
  const daily = useAsyncData(() => getDailyRunStats({ days }), [days], { auto: isManager, errorText: '加载运行趋势失败' })
  const models = useAsyncData(() => getModelUsage({ days }), [days], { auto: isManager, errorText: '加载模型用量失败' })
  // 全站排行与我创建的智能体：排序走 runs，与统计接口默认口径一致
  const allAgents = useAsyncData(() => getAgentUsage({ days, sort: 'runs', limit: 6 }), [days], { auto: isManager, errorText: '加载智能体排行失败' })
  const myAgents = useAsyncData(() => getAgentUsage({ days, mine: true, sort: 'runs', limit: 6 }), [days], { auto: isManager, errorText: '加载我创建的智能体失败' })
  const callerAgents = useAsyncData(() => listAvailableAgents(OPTIONS_PAGE), [], { auto: !isManager, errorText: '加载智能体失败' })
  const recent = useAsyncData(() => listConversations({ page: 1, page_size: 5 }), [], { auto: !isManager, errorText: '加载最近会话失败' })
  const overviewLoading = overview.loading && !overview.data

  return (
    // [&>*]:shrink-0：面板是 overflow-hidden 的 flex 子项，默认会被压到没有高度（指标条整条消失）
    <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-auto pr-0.5 [&>*]:shrink-0">
      <PageHeader
        title={`欢迎回来，${user?.username ?? ''}`}
        description={isManager ? '今天的运行、消耗与待处理事项。' : '选择一个已发布的智能体开始对话。'}
        extra={isManager ? (
          <>
            <Button size="md" icon={<MessageSquare />} onClick={() => navigate('/chat')}>开始对话</Button>
            <Button size="md" icon={<Network />} onClick={() => navigate('/workflows/new')}>新建工作流</Button>
            <Button size="md" variant="primary" icon={<Plus />} onClick={() => navigate('/agents/new')}>创建智能体</Button>
          </>
        ) : <Button size="md" variant="primary" icon={<MessageSquare />} onClick={() => navigate('/chat')}>开始对话</Button>}
      />

      {!isManager ? (
        <CallerHome agents={callerAgents.data?.items ?? null} agentsTotal={callerAgents.data?.total} conversations={recent.data?.items ?? null}
          agentsError={callerAgents.error} conversationsError={recent.error} onRetry={() => { callerAgents.reload(); recent.reload() }}
          onOpenAgent={(a) => navigate(`/agents/${a.id}/chat`)}
          onOpenConversation={(c) => navigate(`/chat?conversation=${c.id}`)} />
      ) : overview.error ? (
        <ErrorState message={overview.error} onRetry={() => overview.reload()} />
      ) : (
        <>
          <KpiCards today={overview.data?.today ?? null} daily={daily.data?.items ?? []} loading={overviewLoading} onGo={navigate} />
          <div className="grid grid-cols-1 gap-3 lg:grid-cols-3">
            <div className="min-w-0 lg:col-span-2">
              <TrendSection daily={daily.data?.items ?? []} days={days} onDaysChange={setDays} loading={daily.loading && !daily.data} error={daily.error} onRetry={() => daily.reload()} />
            </div>
            <TodoPanel pending={overview.data?.pending ?? null} loading={overviewLoading} />
          </div>
          <div className="grid grid-cols-1 gap-3 lg:grid-cols-3">
            <div className="min-w-0 lg:col-span-2"><RecentRuns runs={overview.data?.recent_runs ?? []} loading={overviewLoading} /></div>
            <AgentUsageCard all={allAgents} mine={myAgents} />
          </div>
          <ConsumptionSection models={models.data?.items ?? []} daily={daily.data?.items ?? []} days={days} loading={models.loading && !models.data} error={models.error} onRetry={() => models.reload()} />
          <ResourceSummary resources={overview.data?.resources ?? null} loading={overviewLoading} onGo={navigate} />
        </>
      )}
    </div>
  )
}
