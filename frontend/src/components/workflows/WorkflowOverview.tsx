import { lazy, Suspense } from 'react'
import { Link } from 'react-router-dom'
import { Skeleton } from '@/components/shadcn/skeleton'
import type { WorkflowDetail } from '../../api'
import Badge from '../ui/Badge'
import { InfoItem, InfoList } from '../ui/InfoList'
import Panel from '../ui/Panel'
import EmptyState from '../common/EmptyState'
import ResourceLink from '../common/ResourceLink'
import StatusTag from '../common/StatusTag'
import TimeCell from '../common/TimeCell'
import { describeCron } from '../../utils/cron'
import { paletteOf } from '../../pages/workflow/palette'

// 画布预览依赖 @xyflow（独立 chunk），按需加载，列表与其他页签不背这个体积
const GraphPreview = lazy(() => import('../../pages/workflow/GraphPreview'))

// 工作流概览页签：只读画布在前（看它就知道这个流程做什么），右侧是基本信息与定时任务。
// 节点数、创建人、最近运行、发布时间在页头已有，这里不重复。
interface Props { workflow: WorkflowDetail }

export default function WorkflowOverview({ workflow: wf }: Props) {
  const nodeTypes = Object.entries(wf.node_types || {})
  return (
    <div className="grid grid-cols-1 items-start gap-3 lg:grid-cols-3">
      <Panel className="lg:col-span-2" title="流程图" extra={<Link to={`/workflows/${wf.id}/edit`} className="text-[12.5px] text-primary hover:underline">去编辑</Link>}>
        {wf.node_count ? (
          <Suspense fallback={<Skeleton className="h-56 w-full" />}><GraphPreview graph={wf.graph} /></Suspense>
        ) : <EmptyState description="画布是空的，去编辑器拖入节点" />}
      </Panel>

      <div className="flex min-w-0 flex-col gap-3">
        <Panel title="基本信息">
          <InfoList bare cols={1}>
            {wf.description && <InfoItem label="描述">{wf.description}</InfoItem>}
            <InfoItem label="节点构成">
              {nodeTypes.length ? (
                <span className="flex flex-wrap gap-1">
                  {nodeTypes.map(([t, n]) => <Badge key={t} tone="neutral">{paletteOf(t)?.label ?? t} × {n}</Badge>)}
                </span>
              ) : <span className="text-muted-foreground">还没有节点</span>}
            </InfoItem>
            {/* 草稿修订号只表示改动过几次，与页头的线上版本不是一回事（FR-075） */}
            <InfoItem label="草稿">第 {wf.version} 次修订，<TimeCell value={wf.updated_at} mode="relative" />改过</InfoItem>
            <InfoItem label="创建时间"><TimeCell value={wf.created_at} /></InfoItem>
          </InfoList>
        </Panel>

        <Panel title="定时任务" subtitle={wf.schedules.length ? `${wf.schedules.length} 个` : undefined}>
          {wf.schedules.length ? (
            <ul className="m-0 flex list-none flex-col gap-3 p-0">
              {wf.schedules.map((s) => (
                <li key={s.id} className="flex items-start justify-between gap-2 text-[13px]">
                  <span className="min-w-0">
                    <span className="block truncate"><ResourceLink type="schedule" id={s.id} name={s.name} /></span>
                    <span className="block text-[12px] text-muted-foreground" title={s.cron}>
                      {describeCron(s.cron) ?? s.cron}{s.last_run_at && <> · 最近 <TimeCell value={s.last_run_at} mode="relative" /></>}
                    </span>
                  </span>
                  <StatusTag domain="enabled" value={s.is_enabled} />
                </li>
              ))}
            </ul>
          ) : (
            <p className="m-0 text-[13px] text-muted-foreground">没有定时任务。可以在<Link to="/schedules" className="mx-0.5 text-primary hover:underline">定时任务</Link>里新建并选择这个工作流。</p>
          )}
        </Panel>
      </div>
    </div>
  )
}
