import { Clock, Database, FileText, KeyRound, Network, Bot, Zap, Wrench } from 'lucide-react'
import type { StatsOverview } from '../../api'
import StatCards from '../layout/StatCards'

// 资源概览：各类资源计数（含子状态），点击进对应列表。图标与侧栏同一套，都用次要色。
interface Props { resources: StatsOverview['resources'] | null; loading: boolean; onGo: (path: string) => void }

export default function ResourceSummary({ resources: r, loading, onGo }: Props) {
  const items = [
    { key: 'agents', title: '智能体', value: r?.agents ?? 0, sub: r ? `已发布 ${r.published_agents}` : undefined, icon: <Bot />, onClick: () => onGo('/agents') },
    { key: 'workflows', title: '工作流', value: r?.workflows ?? 0, icon: <Network />, onClick: () => onGo('/workflows') },
    { key: 'kbs', title: '知识库', value: r?.knowledge_bases ?? 0, sub: r ? `文档 ${r.documents}` : undefined, icon: <Database />, onClick: () => onGo('/knowledge-bases') },
    { key: 'templates', title: '提示词模板', value: r?.prompt_templates ?? 0, icon: <FileText />, onClick: () => onGo('/prompt-templates') },
    { key: 'models', title: '模型', value: r?.models ?? 0, sub: r ? `启用 ${r.enabled_models}` : undefined, icon: <Zap />, onClick: () => onGo('/models') },
    { key: 'tools', title: '工具', value: r?.tools ?? 0, icon: <Wrench />, onClick: () => onGo('/tools') },
    { key: 'keys', title: 'API Key', value: r?.api_keys ?? 0, sub: r ? '启用中' : undefined, icon: <KeyRound />, onClick: () => onGo('/api-keys') },
    { key: 'schedules', title: '定时任务', value: r?.schedules ?? 0, sub: r ? '启用中' : undefined, icon: <Clock />, onClick: () => onGo('/schedules') },
  ]
  return <StatCards items={items} loading={loading} cols={8} />
}
