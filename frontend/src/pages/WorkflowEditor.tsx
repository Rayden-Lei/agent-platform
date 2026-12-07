import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ReactFlow, ReactFlowProvider, Background, BackgroundVariant, Controls, MiniMap, addEdge, useReactFlow } from '@xyflow/react'
import type { Connection, XYPosition } from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { toast } from 'sonner'
import { useNavigate, useParams } from 'react-router-dom'
import { testRunWorkflow } from '../api'
import { PaletteList, paletteOf, startVariablesOf, toGraph, type FlowEdgeType, type FlowNodeType } from './workflow/palette'
import { nodeTypes } from './workflow/FlowNode'
import ConfigPanel from './workflow/ConfigPanel'
import { isErrorBranchNode, nextBranchLabel } from './workflow/edgeBranches'
import EditorHeader from './workflow/EditorHeader'
import { DeleteNodesModal, useDeleteConfirm } from './workflow/DeleteNodesConfirm'
import { useNodeOptions } from './workflow/useNodeOptions'
import { useNodeDetails, useWorkflowDraft } from './workflow/useWorkflowDraft'
import { useSaveAndPublish } from './workflow/useSaveAndPublish'
import { useChecklistPanel } from './workflow/useChecklistPanel'
import { useNodeEditing, emptyLookups, type NodeLookups } from './workflow/useNodeEditing'
import { reportInvalidNode } from './workflow/locate'
import ChecklistPanel from './workflow/ChecklistPanel'
import { useGuardedNavigate } from '../hooks/useGuardedNavigate'
import { Sheet, SheetContent, SheetHeader, SheetTitle } from '@/components/shadcn/sheet'
import Button from '../components/ui/Button'
import ErrorState from '../components/common/ErrorState'
import WorkflowPublishModal from '../components/workflows/WorkflowPublishModal'

// 工作流画布编辑器（基于 @xyflow/react）：左侧节点库拖拽或点击建节点，中间画布连线编排，
// 右侧为节点/连线配置面板（改动即写回）；支持测试运行与保存（新建/更新）。
// 节点库常量与序列化在 ./workflow/palette，节点外观在 ./workflow/FlowNode，配置表单在 ./workflow/NodeConfigForm，右侧面板在 ./workflow/ConfigPanel；
// 草稿加载与未保存标记在 ./workflow/useWorkflowDraft，保存与发布在 ./workflow/useSaveAndPublish，
// 下拉数据在 ./workflow/useNodeOptions，顶栏与删除确认各自一个文件。
function EditorInner() {
  const navigate = useNavigate()
  const { id } = useParams()
  const guardedNavigate = useGuardedNavigate()
  const {
    isNew, name, setName, description, setDescription,
    nodes, setNodes, onNodesChange, edges, setEdges, onEdgesChange,
    publishState, setPublishState, loadError, markSaved, stamp, setStamp, reload,
  } = useWorkflowDraft(id)
  // 算节点摘要 / 收集工具参数要用的下拉数据：由编辑器持有 ref，每渲染后写入最新值
  // （选中状态来自 useNodeEditing，用 ref 才不会形成循环依赖）
  const lookupsRef = useRef<NodeLookups>(emptyLookups)
  // 当前选中的节点/连线与节点配置表单：由 useNodeEditing 管（主文件有 300 行上限）
  const {
    selectedNode, selectedEdge, nodeValues, nodeErrorField, edgeLabel,
    selectNode, selectEdge, clearSelection, onNodeChange, changeEdgeLabel,
  } = useNodeEditing({ edges, setNodes, setEdges, lookupsRef })
  // 选中工具节点的工具名取表单的当前值：selectedNode 是点选那一刻的快照，下拉换了工具它不会跟着变
  // （2026-11-29 前参数表单按快照取声明，换工具后仍显示上一个工具的参数，要重新点一下节点才对）
  const selectedToolName = selectedNode?.data.nodeType === 'tool' ? nodeValues.tool_name : undefined
  const options = useNodeOptions(nodes, selectedToolName)
  const { agents, tools, kbs, agentList } = options
  useNodeDetails(setNodes, edges, { ready: options.ready, agents: agentList, tools: tools.items })
  // 当前选中节点绑定的工具的参数声明：工具节点按声明逐字段渲染参数（docs/17 §3）
  const selectedToolParams = tools.find(selectedToolName)?.config?.parameters
  lookupsRef.current = { agentList, tools: tools.items, toolParams: selectedToolParams }
  // 测试运行状态：按开始节点声明填的入参 / 结果 / 请求中标记（docs/15 WF-04：不再手写 JSON 字典）
  const [testInputs, setTestInputs] = useState<Record<string, unknown>>({})
  const [testResult, setTestResult] = useState<any>(null)
  const [testing, setTesting] = useState(false)
  const [showPalette, setShowPalette] = useState(false)
  const deletion = useDeleteConfirm()
  const canvasRef = useRef<HTMLDivElement>(null)
  const { screenToFlowPosition, deleteElements, fitView, getNode } = useReactFlow()
  const [isMobile, setIsMobile] = useState(() => typeof window !== 'undefined' && window.innerWidth < 768)

  useEffect(() => {
    const mq = window.matchMedia('(max-width: 767px)')
    const onChange = () => setIsMobile(mq.matches)
    onChange()
    mq.addEventListener('change', onChange)
    return () => mq.removeEventListener('change', onChange)
  }, [])

  // 新建节点：拖放时用落点坐标；点击节点库条目不带坐标，放到当前视口中心
  // （触屏上拖不了，移动端只能点击，docs/15 WF-01）
  const viewportCenter = (): XYPosition => {
    const rect = canvasRef.current?.getBoundingClientRect()
    if (!rect) return { x: 80, y: 80 }
    const c = screenToFlowPosition({ x: rect.left + rect.width / 2, y: rect.top + rect.height / 2 })
    // 75 / 25 约是节点宽高的一半，让节点中心落在视口中心；连续点击时逐个错开，免得叠成一个看不出来
    const offset = (nodes.length % 5) * 24
    return { x: c.x - 75 + offset, y: c.y - 25 + offset }
  }
  const addNode = (type: string, position?: XYPosition) => {
    const palette = paletteOf(type)
    if (!palette) return
    const pos = position ?? viewportCenter()
    setNodes((nds) => nds.concat({ id: 'node_' + Date.now(), type: 'flow', position: pos, data: { ...palette, nodeType: type, config: {}, detail: '' } }))
  }
  // 拖拽建节点：dragstart 时把节点类型写入 dataTransfer，drop 时把鼠标坐标换算成画布坐标作为初始位置
  const onDragStart = (event: any, type: string) => { event.dataTransfer.setData('application/reactflow', type); event.dataTransfer.effectAllowed = 'move' }
  const onDrop = (event: any) => {
    event.preventDefault()
    addNode(event.dataTransfer.getData('application/reactflow'), screenToFlowPosition({ x: event.clientX, y: event.clientY }))
  }
  // 从节点拖线到另一节点：来源是条件 / 循环 / 审核节点、或配了失败分支的动作节点时自动填第一个还没用过的分支值（edgeBranches.ts）
  const onConnect = useCallback((conn: Connection) => setEdges((eds) => addEdge<FlowEdgeType>(
    { ...conn, label: nextBranchLabel(getNode(conn.source)?.data?.nodeType as string | undefined, conn.source, eds, isErrorBranchNode(getNode(conn.source))) }, eds)), [setEdges, getNode])

  const onNodeClick = (_: React.MouseEvent, node: FlowNodeType) => selectNode(node)
  const onEdgeClick = (_: React.MouseEvent, edge: FlowEdgeType) => selectEdge(edge)
  const onPaneClick = () => clearSelection()

  // 删除后清掉指向已删元素的选中，否则右侧面板还停在已删的节点上（Backspace 删除此前就有这个问题）
  const onDeleted = ({ nodes: ns, edges: es }: { nodes: FlowNodeType[]; edges: FlowEdgeType[] }) => {
    if (selectedNode && ns.some((n) => n.id === selectedNode.id)) clearSelection()
    if (selectedEdge && es.some((e) => e.id === selectedEdge.id)) clearSelection()
  }
  const deleteSelected = () => deleteElements({ nodes: selectedNode ? [{ id: selectedNode.id }] : [], edges: selectedEdge ? [{ id: selectedEdge.id }] : [] })

  // 把某个节点移到视口中央（检查清单点项定位用）
  const fitTo = (nodeId: string) => fitView({ nodes: [{ id: nodeId }], maxZoom: 1.2, duration: 300 })

  // 有节点配置校验不过时拦下保存与测试运行：提示是哪个节点，选中它并移到视口里（AC-034 ③）
  const blockedByInvalidNode = () => reportInvalidNode(nodes, selectedNode?.id, selectNode, fitTo)

  // 测试运行：把当前画布序列化成与保存一致的 graph，提交给后端试跑（不落库），
  // 结果分成功/待审核/失败三种状态展示；图校验失败的 400 直接提示 detail
  const doTest = async () => {
    if (blockedByInvalidNode()) return
    setTesting(true); setTestResult(null)
    // 空串按未填处理（后端对必填缺值给 400，文案更准确，前端不重复校验）
    const inputs: Record<string, unknown> = {}
    Object.entries(testInputs).forEach(([k, v]) => { if (v !== undefined && v !== '') inputs[k] = v })
    try { setTestResult(await testRunWorkflow({ graph: toGraph(nodes, edges), inputs }) as any) } catch (e: any) { toast.error(e.response?.data?.detail || '测试失败') } finally { setTesting(false) }
  }

  // 检查清单（docs/15 WF-03）：图变化后防抖校验、点项定位、发布前拦截、409 冲突后的重载
  const { checklist, open: checklistOpen, setOpen: setChecklistOpen, openPanel, locateNode, openPublish, onConflict } =
    useChecklistPanel({ nodes, edges, selectNode, fitTo, reload })

  // 保存与发布序列化的是同一份 graph，与测试运行一致
  const { saving, publishing, showPublish, setShowPublish, onSave, onPublish } = useSaveAndPublish({
    id, isNew, name, description, graph: () => toGraph(nodes, edges), blocked: blockedByInvalidNode, testing, markSaved, setPublishState,
    updatedAt: stamp.updatedAt, onStamp: (updatedAt) => setStamp({ updatedAt }), onConflict,
  })

  // 发布前有 error 时先打开清单而不是直接发请求（清单能逐条定位到出问题的节点）
  const onPublishClick = async () => { if (await openPublish()) setShowPublish(true) }

  // 开始节点声明的输入变量：测试运行区按它生成输入框
  const startVariables = useMemo(() => startVariablesOf(nodes), [nodes])

  // 连线的来源节点：决定连线配置面板给哪组分支值（条件 / 循环 / 审核 / 配了失败分支的动作节点；
  // 并行与普通连线没有分支值）
  const edgeSourceNode = selectedEdge ? nodes.find((n) => n.id === selectedEdge.source) : undefined
  const edgeSourceType = edgeSourceNode?.data?.nodeType

  const configContent = (
    <ConfigPanel
      selectedNode={selectedNode}
      selectedEdge={selectedEdge}
      edgeSourceType={edgeSourceType ?? undefined}
      edgeSourceErrorBranch={isErrorBranchNode(edgeSourceNode)}
      nodeError={nodes.find((n) => n.id === selectedNode?.id)?.data.configError as string | undefined}
      nodeValues={nodeValues}
      onNodeChange={onNodeChange}
      nodeErrorField={nodeErrorField}
      agents={agents}
      tools={tools}
      kbs={kbs}
      toolParams={selectedToolParams}
      edgeLabel={edgeLabel}
      onEdgeLabelChange={changeEdgeLabel}
      onDelete={deleteSelected}
      testVariables={startVariables}
      testInputs={testInputs}
      onTestInputsChange={setTestInputs}
      testing={testing}
      testResult={testResult}
      onTest={doTest}
    />
  )

  if (loadError) {
    return (
      <div className="flex min-h-0 flex-1 flex-col">
        <ErrorState message={loadError} />
        <div className="text-center"><Button variant="secondary" size="md" onClick={() => navigate('/workflows')}>返回工作流列表</Button></div>
      </div>
    )
  }

  // ReactFlow 始终挂载：拖放落点只挂在它上面，空画布时若只渲染提示，第一个节点就拖不进来（2026-09-25 修）。
  // 空态提示浮在画布上且不接收鼠标事件。fitView 只给已有工作流：它会排队到节点加载并测量后才执行；
  // 新建时开着它，拖进第一个节点画布会放大居中到这一个节点上
  const canvas = (
    <div ref={canvasRef} className="relative min-h-0 min-w-0 flex-1 overflow-hidden rounded-xl border border-border bg-secondary">
      <ReactFlow nodes={nodes} edges={edges} onNodesChange={onNodesChange} onEdgesChange={onEdgesChange} onConnect={onConnect}
        onNodeClick={onNodeClick} onEdgeClick={onEdgeClick} onPaneClick={onPaneClick} onDrop={onDrop}
        onBeforeDelete={deletion.confirmDelete} onDelete={onDeleted}
        onDragOver={(e) => { e.preventDefault(); e.dataTransfer.dropEffect = 'move' }} nodeTypes={nodeTypes} fitView={!isNew}
        defaultEdgeOptions={{ style: { stroke: 'var(--border-strong)', strokeWidth: 1.5 }, markerEnd: { type: 'arrowclosed', color: 'var(--border-strong)' } }}>
        <Background variant={BackgroundVariant.Dots} gap={18} size={1.2} color="var(--border)" />
        <Controls />
        {!isMobile && <MiniMap pannable zoomable nodeColor="var(--bg-soft)" maskColor="rgba(241,245,249,0.7)" />}
      </ReactFlow>
      {nodes.length === 0 && (
        <div className="pointer-events-none absolute left-0 right-0 top-20 text-center text-[13px] text-muted-foreground">
          {isMobile ? '点左上角"节点"添加节点开始编排' : '从节点库拖入或点击节点开始编排'}
        </div>
      )}
    </div>
  )

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <EditorHeader
        isNew={isNew}
        isMobile={isMobile}
        name={name}
        description={description}
        onNameChange={setName}
        onDescriptionChange={setDescription}
        onBack={() => guardedNavigate(isNew ? '/workflows' : `/workflows/${id}`)}
        onOpenPalette={() => setShowPalette(true)}
        publishState={publishState}
        saving={saving}
        publishing={publishing}
        testing={testing}
        onPublish={onPublishClick}
        onSave={onSave}
        checklistErrorCount={checklist.errorCount}
        checklistWarningCount={checklist.warningCount}
        onOpenChecklist={openPanel}
      />

      {isMobile ? (
        <div className="flex min-h-0 flex-1">{canvas}</div>
      ) : (
        <div className="flex min-h-0 flex-1 gap-3">
          <div className="w-[136px] shrink-0 overflow-auto rounded-xl border border-border bg-card p-2">
            <PaletteList onDragStart={onDragStart} onAdd={(t) => addNode(t)} />
          </div>
          {canvas}
          <div className="w-[320px] shrink-0 overflow-auto rounded-xl border border-border bg-card p-4">
            {configContent}
          </div>
        </div>
      )}

      <Sheet open={isMobile && showPalette} onOpenChange={(open) => { if (!open) setShowPalette(false) }}>
        <SheetContent side="left" className="w-[220px] p-4">
          <SheetHeader className="p-0"><SheetTitle className="text-[14px]">节点库</SheetTitle></SheetHeader>
          <div className="mt-3">
            <PaletteList onDragStart={onDragStart} onAdd={(t) => { addNode(t); setShowPalette(false) }} />
          </div>
        </SheetContent>
      </Sheet>

      <Sheet open={isMobile && !!(selectedNode || selectedEdge)} onOpenChange={(open) => { if (!open) clearSelection() }}>
        <SheetContent side="bottom" className="h-[75%] p-4">
          <SheetHeader className="p-0">
            <SheetTitle className="text-[14px]">{selectedNode ? '节点配置 · ' + selectedNode.data.label : selectedEdge ? '连线配置' : '配置'}</SheetTitle>
          </SheetHeader>
          <div className="mt-3 overflow-auto">{configContent}</div>
        </SheetContent>
      </Sheet>

      <Sheet open={checklistOpen} onOpenChange={setChecklistOpen}>
        <SheetContent side="right" className="w-[380px] p-4">
          <SheetHeader className="p-0">
            <SheetTitle className="text-[14px]">检查清单</SheetTitle>
          </SheetHeader>
          <div className="mt-3 min-h-0 flex-1 overflow-auto">
            <ChecklistPanel
              errors={checklist.errors}
              warnings={checklist.warnings}
              error={checklist.error}
              loading={checklist.loading}
              onLocate={locateNode}
            />
          </div>
        </SheetContent>
      </Sheet>

      <WorkflowPublishModal
        target={showPublish ? {
          name, draftVersion: publishState.draftVersion, publishedVersion: publishState.publishedVersion, nodeCount: nodes.length,
        } : null}
        onClose={() => setShowPublish(false)}
        onPublish={onPublish}
      />

      <DeleteNodesModal pending={deletion.pending} onSettle={deletion.settle} />
    </div>
  )
}

// 外层用 ReactFlowProvider 包裹：EditorInner 里 useReactFlow 的坐标换算等能力依赖它
export default function WorkflowEditor() {
  return <ReactFlowProvider><EditorInner /></ReactFlowProvider>
}
