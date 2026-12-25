import { useMemo, type ReactNode, type RefObject } from 'react'
import { ReactFlow, Background, BackgroundVariant, Controls, MiniMap, type ReactFlowProps } from '@xyflow/react'
import { nodeTypes } from './FlowNode'
import { EDGE_OPTIONS, outletSignature, withOutlets } from './graphModel'
import type { FlowEdgeType, FlowNodeType } from './palette'
import { RunOverlayContext, type RunOverlay } from './debug/nodeStates'

const DELETE_KEYS = ['Backspace', 'Delete'] // 放在组件外：每次渲染换新数组，React Flow 会反复解绑重绑按键

// 编辑器的画布：React Flow 的接线、工具条、小地图与空态；看某次运行时把各节点的状态叠加上去。图的内容与选中状态都在 WorkflowEditor。
type FlowProps = Required<Pick<ReactFlowProps<FlowNodeType, FlowEdgeType>, 'onNodesChange' | 'onEdgesChange' | 'onConnect' | 'onDrop' | 'onDelete' | 'onPaneClick'>>
interface Props extends FlowProps {
  containerRef: RefObject<HTMLDivElement | null>
  nodes: FlowNodeType[]
  edges: FlowEdgeType[]
  isNew: boolean
  isMobile: boolean
  overlay: RunOverlay | null
  toolbar: ReactNode
  onSelectNode: (node: FlowNodeType) => void
  onSelectEdge: (edge: FlowEdgeType) => void
}

export default function EditorCanvas({ containerRef, nodes, edges, isNew, isMobile, overlay, toolbar, onSelectNode, onSelectEdge, ...flow }: Props) {
  const outlets = outletSignature(nodes)
  const canvasEdges = useMemo(() => withOutlets(edges, outlets), [edges, outlets])
  // 画布上的连线是配过出口的副本（分支名写在出口旁、线上不重复），配置面板要拿原来那条
  const selectOwnEdge = (id: string) => { const own = edges.find((e) => e.id === id); if (own) onSelectEdge(own) }
  // ReactFlow 始终挂载：拖放落点只挂在它上面，空画布时若只渲染提示，第一个节点就拖不进来（2026-09-25 修）。
  // 空态提示浮在画布上且不接收鼠标事件。fitView 只给已有工作流：它会排队到节点加载并测量后才执行；
  // 新建时开着它，拖进第一个节点画布会放大居中到这一个节点上
  return (
    <div ref={containerRef} className="relative min-h-0 min-w-0 flex-1 overflow-hidden rounded-xl border border-border bg-[var(--bg-soft-2)]">
      <RunOverlayContext.Provider value={overlay}>
        <ReactFlow {...flow} nodes={nodes} edges={canvasEdges} nodeTypes={nodeTypes}
          onNodeClick={(_, node) => onSelectNode(node)} onEdgeClick={(_, edge) => selectOwnEdge(edge.id)}
          onDragOver={(e) => { e.preventDefault(); e.dataTransfer.dropEffect = 'move' }} fitView={!isNew}
          minZoom={0.2} fitViewOptions={{ maxZoom: 1.2, padding: 0.15 }} deleteKeyCode={DELETE_KEYS} defaultEdgeOptions={EDGE_OPTIONS}>
          <Background variant={BackgroundVariant.Dots} gap={18} size={1.2} color="var(--border)" />
          {toolbar}
          <Controls />
          {!isMobile && <MiniMap pannable zoomable />}
        </ReactFlow>
      </RunOverlayContext.Provider>
      {nodes.length === 0 && (
        <div className="pointer-events-none absolute left-0 right-0 top-20 text-center text-[13px] text-muted-foreground">
          {isMobile ? '点左上角"节点"添加节点开始编排' : '从节点库拖入或点击节点开始编排'}
        </div>
      )}
    </div>
  )
}
