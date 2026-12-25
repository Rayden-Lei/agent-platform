import { lazy, Suspense, useMemo } from 'react'
import { getRunGraph, type RunDetail } from '../../api'
import { useAsyncData } from '../../hooks/useAsyncData'
import { runOverlay, RunOverlayContext } from '../../pages/workflow/debug/nodeStates'
import { Skeleton } from '@/components/shadcn/skeleton'
import Panel from '../ui/Panel'

// 画布预览依赖 @xyflow（独立 chunk），打开节点日志页签才加载
const GraphPreview = lazy(() => import('../../pages/workflow/GraphPreview'))

// 流程回放（docs/15 WF-09）：在这次运行当时执行的那张图上，标出每个节点的状态、耗时与没走到的分支。
// 图取的是当时的版本，不是工作流现在的样子；没有留下图的（很早以前的运行）整块不显示，下面的节点日志照常。
export default function RunReplay({ run }: { run: RunDetail }) {
  const { data: graph, loading } = useAsyncData(() => getRunGraph(run.id), [run.id])
  const overlay = useMemo(() => (graph ? runOverlay(run, graph.nodes.map((n) => n.id)) : null), [run, graph])
  if (!graph && !loading) return null
  return (
    <Panel title="流程回放" subtitle="变淡的节点这次没有走到">
      {graph
        ? <RunOverlayContext.Provider value={overlay}><Suspense fallback={<Skeleton className="h-[320px] w-full" />}><GraphPreview graph={graph} height={320} /></Suspense></RunOverlayContext.Provider>
        : <Skeleton className="h-[320px] w-full" />}
    </Panel>
  )
}
