import { useMemo } from 'react'
import { ReactFlow, ReactFlowProvider, Background, BackgroundVariant, Controls } from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { listAgents, listKBs, OPTIONS_PAGE, type WorkflowGraph } from '../../api'
import { useAsyncData } from '../../hooks/useAsyncData'
import { EDGE_OPTIONS, fromGraph, outletSignature, withOutlets } from './graphModel'
import { buildDetail, degreeOf } from './palette'
import { nodeTypes } from './FlowNode'

// 只读的画布预览：与编辑器同一套节点外观与摘要，但不可拖拽 / 连线 / 选中；用于详情页概览。
interface Props { graph: WorkflowGraph; height?: number }

export default function GraphPreview({ graph, height = 360 }: Props) {
  // 摘要里智能体与知识库要查名称（工具摘要直接是工具名）：按图里引用的 id 一次取回，
  // 此前取前 100 个智能体，排在 100 名以外的节点会显示成"未选择智能体"（docs/09 第 3 节）
  const idsOf = (type: string, field: string) => [...new Set((graph.nodes || [])
    .filter((n) => n.type === type && typeof n.config?.[field] === 'number')
    .map((n) => n.config[field] as number))].slice(0, OPTIONS_PAGE.page_size).join(',')
  const agentIds = idsOf('agent', 'agent_id')
  const kbIds = idsOf('kb_retrieval', 'kb_id')
  const names = useAsyncData(async () => {
    const [agents, kbs] = await Promise.all([
      agentIds ? listAgents({ ...OPTIONS_PAGE, ids: agentIds }) : null,
      kbIds ? listKBs({ ...OPTIONS_PAGE, ids: kbIds }) : null,
    ])
    return { agents: agents?.items ?? [], kbs: kbs?.items ?? [] }
  }, [agentIds, kbIds])
  const { nodes, edges } = useMemo(() => {
    const canvas = fromGraph(graph)
    return {
      nodes: canvas.nodes.map((n) => ({
        ...n, draggable: false, connectable: false, selectable: false,
        data: { ...n.data, detail: buildDetail(n.data.nodeType, n.data.config, names.data ?? { agents: [], kbs: [] }, degreeOf(n.id, canvas.edges)) },
      })),
      edges: withOutlets(canvas.edges, outletSignature(canvas.nodes)),
    }
  }, [graph, names.data])

  return (
    <div style={{ height, border: '1px solid var(--border)', borderRadius: 10, overflow: 'hidden', background: 'var(--bg-soft-2)' }}>
      <ReactFlowProvider>
        <ReactFlow nodes={nodes} edges={edges} nodeTypes={nodeTypes} fitView minZoom={0.2} fitViewOptions={{ maxZoom: 1.2, padding: 0.12 }} nodesDraggable={false} nodesConnectable={false} elementsSelectable={false} zoomOnScroll={false} preventScrolling={false}
          defaultEdgeOptions={EDGE_OPTIONS} proOptions={{ hideAttribution: true }}>
          <Background variant={BackgroundVariant.Dots} gap={18} size={1.2} color="var(--border)" />
          <Controls showInteractive={false} />
        </ReactFlow>
      </ReactFlowProvider>
    </div>
  )
}
