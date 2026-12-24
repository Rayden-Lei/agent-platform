import { useMemo } from 'react'
import { ReactFlow, ReactFlowProvider, Background, BackgroundVariant, Controls } from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { listAgents, OPTIONS_PAGE, type WorkflowGraph } from '../../api'
import { useAsyncData } from '../../hooks/useAsyncData'
import { buildDetail, degreeOf, paletteOf } from './palette'
import { nodeTypes } from './FlowNode'

// 只读的画布预览：与编辑器同一套节点外观与摘要，但不可拖拽 / 连线 / 选中；用于详情页概览。
interface Props { graph: WorkflowGraph; height?: number }

export default function GraphPreview({ graph, height = 360 }: Props) {
  // 摘要里只有智能体要查名称（工具摘要直接是工具名）：按图里引用的 id 一次取回，
  // 此前取前 100 个智能体，排在 100 名以外的节点会显示成"未选择智能体"（docs/09 第 3 节）
  const agentIds = useMemo(() => [...new Set((graph.nodes || [])
    .filter((n) => n.type === 'agent' && typeof n.config?.agent_id === 'number')
    .map((n) => n.config.agent_id as number))].slice(0, OPTIONS_PAGE.page_size), [graph])
  const refs = useAsyncData(
    async () => (agentIds.length ? (await listAgents({ ...OPTIONS_PAGE, ids: agentIds.join(',') })).items : []),
    [agentIds.join(',')],
  )
  const edges = useMemo(() => (graph.edges || []).map((e, i) => ({ id: 'e' + i, source: e.from, target: e.to, label: e.when || undefined })), [graph])
  const nodes = useMemo(() => (graph.nodes || []).map((n) => ({
    id: n.id,
    type: 'flow',
    position: { x: n.position?.x ?? 80, y: n.position?.y ?? 80 },
    draggable: false,
    connectable: false,
    selectable: false,
    data: { ...paletteOf(n.type), nodeType: n.type, config: n.config || {}, detail: buildDetail(n.type, n.config || {}, refs.data ?? [], [], degreeOf(n.id, edges)) },
  })), [graph, edges, refs.data])

  return (
    <div style={{ height, border: '1px solid var(--border)', borderRadius: 10, overflow: 'hidden', background: 'var(--bg-soft-2)' }}>
      <ReactFlowProvider>
        <ReactFlow nodes={nodes} edges={edges} nodeTypes={nodeTypes} fitView nodesDraggable={false} nodesConnectable={false} elementsSelectable={false} zoomOnScroll={false} preventScrolling={false}
          defaultEdgeOptions={{ style: { stroke: 'var(--fg-subtle)', strokeWidth: 1.5 }, markerEnd: { type: 'arrowclosed', color: 'var(--fg-subtle)' } }} proOptions={{ hideAttribution: true }}>
          <Background variant={BackgroundVariant.Dots} gap={18} size={1.2} color="var(--border)" />
          <Controls showInteractive={false} />
        </ReactFlow>
      </ReactFlowProvider>
    </div>
  )
}
