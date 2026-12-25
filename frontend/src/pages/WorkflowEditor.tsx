import { useEffect, useRef, useState } from 'react'
import { ReactFlowProvider, useReactFlow } from '@xyflow/react'
import type { XYPosition } from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { toast } from 'sonner'
import { useNavigate, useParams } from 'react-router-dom'
import { PaletteList, toGraph, type FlowEdgeType, type FlowNodeType } from './workflow/palette'
import CanvasToolbar from './workflow/CanvasToolbar'
import ConfigPanel from './workflow/ConfigPanel'
import { isErrorBranchNode } from './workflow/edgeBranches'
import EditorCanvas from './workflow/EditorCanvas'
import EditorHeader from './workflow/EditorHeader'
import { nameOf, titleProblem } from './workflow/graphModel'
import { describeRef, expressionGroups, variableGroups } from './workflow/variables'
import { useCanvasEditing } from './workflow/useCanvasEditing'
import { useCanvasShortcuts } from './workflow/useCanvasShortcuts'
import { useGraphHistory } from './workflow/useGraphHistory'
import { useNodeOptions } from './workflow/useNodeOptions'
import { useNodeDetails, useWorkflowDraft } from './workflow/useWorkflowDraft'
import { useSaveAndPublish } from './workflow/useSaveAndPublish'
import { useChecklistPanel } from './workflow/useChecklistPanel'
import { useNodeEditing, emptyLookups, type NodeLookups } from './workflow/useNodeEditing'
import { reportInvalidNode } from './workflow/locate'
import EditorSheets from './workflow/EditorSheets'
import SidePanel, { type PanelTab } from './workflow/SidePanel'
import DebugPanel from './workflow/debug/DebugPanel'
import { useDebugRun } from './workflow/debug/useDebugRun'
import { useGuardedNavigate } from '../hooks/useGuardedNavigate'
import { useIsMobile } from '../hooks/useIsMobile'
import Button from '../components/ui/Button'
import ErrorState from '../components/common/ErrorState'
import WorkflowPublishModal from '../components/workflows/WorkflowPublishModal'

// 工作流画布编辑器（基于 @xyflow/react）：左侧节点库拖拽或点击建节点，中间画布连线编排，
// 右侧面板两个页签：节点/连线配置（改动即写回）与调试（试运行当前画布）。
// 节点库常量与序列化在 ./workflow/palette、./workflow/graphModel，画布接线在 ./workflow/EditorCanvas，节点外观在 ./workflow/FlowNode，配置表单在 ./workflow/NodeConfigForm，
// 右侧面板在 ./workflow/SidePanel（配置 ConfigPanel、调试 ./workflow/debug）；草稿加载与未保存标记在 ./workflow/useWorkflowDraft，保存与发布在 ./workflow/useSaveAndPublish，
// 添加 / 连线 / 复制粘贴 / 自动整理在 ./workflow/useCanvasEditing，撤销重做在 ./workflow/useGraphHistory，下拉数据在 ./workflow/useNodeOptions。
function EditorInner() {
  const navigate = useNavigate()
  const { id } = useParams()
  const guardedNavigate = useGuardedNavigate()
  const {
    isNew, name, setName, description, setDescription,
    nodes, setNodes, onNodesChange, edges, setEdges, onEdgesChange,
    publishState, setPublishState, loadError, markSaved, stamp, setStamp, reload, loadSeq,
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
  const { agents, tools, kbs, names } = options
  useNodeDetails(setNodes, edges, { ready: options.ready, names })
  // 当前选中节点绑定的工具的参数声明：工具节点按声明逐字段渲染参数（docs/17 §3）
  const selectedToolParams = tools.find(selectedToolName)?.config?.parameters
  lookupsRef.current = { names, toolParams: selectedToolParams }
  // 试运行（docs/15 WF-07）：状态叠加在画布上，入参与结果在右侧「调试」页签
  const debug = useDebugRun(isNew ? null : Number(id))
  const [panel, setPanel] = useState<PanelTab>('config')
  const configureNode = (node: FlowNodeType) => { selectNode(node); setPanel('config') }
  const [showPalette, setShowPalette] = useState(false)
  const canvasRef = useRef<HTMLDivElement>(null)
  const { screenToFlowPosition, deleteElements, fitView } = useReactFlow()
  const isMobile = useIsMobile()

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
  // 等新位置渲染、量完尺寸再移视口，否则按旧位置算
  const fitAll = () => window.setTimeout(() => fitView({ maxZoom: 1.2, padding: 0.15, duration: 300 }), 50)
  const { addNode, onConnect, copySelected, paste, duplicate, arrange } = useCanvasEditing({ nodes, edges, setNodes, setEdges, viewportCenter, selectNode: configureNode, fitAll })
  // 撤销后右侧面板跟着换成恢复后的内容；选中的节点被撤没了就收起
  const history = useGraphHistory({
    nodes, edges, setNodes, setEdges, loadSeq,
    onRestore: (restored) => {
      const current = restored.find((n) => n.id === selectedNode?.id)
      if (current) selectNode(current)
      else clearSelection()
    },
  })
  // 拖拽建节点：dragstart 时把节点类型写入 dataTransfer，drop 时把鼠标坐标换算成画布坐标作为初始位置
  const onDragStart = (event: any, type: string) => { event.dataTransfer.setData('application/reactflow', type); event.dataTransfer.effectAllowed = 'move' }
  const onDrop = (event: any) => {
    event.preventDefault()
    addNode(event.dataTransfer.getData('application/reactflow'), screenToFlowPosition({ x: event.clientX, y: event.clientY }))
  }

  // 删除后清掉指向已删元素的选中，否则右侧面板还停在已删的节点上（Backspace 删除此前就有这个问题）。
  // 误删靠撤销找回（2026-12-25 起；之前没有撤销，删节点前要弹窗确认）
  const undoRef = useRef(history.undo)
  useEffect(() => { undoRef.current = history.undo })
  const onDeleted = ({ nodes: ns, edges: es }: { nodes: FlowNodeType[]; edges: FlowEdgeType[] }) => {
    if (selectedNode && ns.some((n) => n.id === selectedNode.id)) clearSelection()
    if (selectedEdge && es.some((e) => e.id === selectedEdge.id)) clearSelection()
    if (ns.length) {
      toast(ns.length === 1 ? `已删除「${nameOf(ns[0])}」` : `已删除 ${ns.length} 个节点`, { action: { label: '撤销', onClick: () => undoRef.current() } })
    }
  }
  const deleteSelected = () => deleteElements({ nodes: selectedNode ? [{ id: selectedNode.id }] : [], edges: selectedEdge ? [{ id: selectedEdge.id }] : [] })

  // 把某个节点移到视口中央（检查清单点项定位用）
  const fitTo = (nodeId: string) => fitView({ nodes: [{ id: nodeId }], maxZoom: 1.2, duration: 300 })

  // 有节点配置校验不过时拦下保存与试运行：提示是哪个节点，选中它并移到视口里（AC-034 ③）
  const blockedByInvalidNode = () => {
    const blocked = reportInvalidNode(nodes, selectedNode?.id, selectNode, fitTo)
    if (blocked) setPanel('config')
    return blocked
  }

  // 试运行跑的是画布现在的样子，与保存序列化的是同一份 graph
  const startTrial = () => { if (!blockedByInvalidNode()) void debug.start(toGraph(nodes, edges)) }

  // 点运行结果里的某一行：在画布上选中那个节点并移到视口里。以前的运行里有、现在图里已经删掉的节点只能取消选中
  const focusNode = (nodeId: string) => {
    const node = nodes.find((n) => n.id === nodeId)
    setNodes((prev) => prev.map((n) => ({ ...n, selected: n.id === nodeId })))
    if (!node) { clearSelection(); return }
    selectNode(node)
    fitTo(nodeId)
  }

  // 检查清单（docs/15 WF-03）：图变化后防抖校验、点项定位、发布前拦截、409 冲突后的重载
  const { checklist, open: checklistOpen, setOpen: setChecklistOpen, openPanel, locateNode, openPublish, onConflict } =
    useChecklistPanel({ nodes, edges, selectNode: configureNode, fitTo, reload })

  const { saving, publishing, showPublish, setShowPublish, onSave, onPublish } = useSaveAndPublish({
    id, isNew, name, description, graph: () => toGraph(nodes, edges), blocked: blockedByInvalidNode, markSaved, setPublishState,
    updatedAt: stamp.updatedAt, onStamp: (updatedAt) => setStamp({ updatedAt }), onConflict,
  })

  // 发布前有 error 时先打开清单而不是直接发请求（清单能逐条定位到出问题的节点）
  const onPublishClick = async () => { if (await openPublish()) setShowPublish(true) }

  useCanvasShortcuts({ undo: history.undo, redo: history.redo, copy: copySelected, paste, duplicate, save: onSave })

  // 名称与可引用的变量要看画布的当前内容；selectedNode 是点选那一刻的快照
  const liveNode = nodes.find((n) => n.id === selectedNode?.id)
  const changeTitle = (title: string) => setNodes((prev) => prev.map((n) => (n.id === selectedNode?.id ? { ...n, data: { ...n.data, title: title || undefined } } : n)))
  const refs = { groups: liveNode ? variableGroups(liveNode.id, nodes, edges, debug.outputs) : [], describe: (value: string | undefined) => describeRef(value, nodes) }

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
      nodeTitle={liveNode?.data.title ?? ''}
      titleProblem={liveNode && titleProblem(liveNode, nodes)}
      onTitleChange={changeTitle}
      refs={refs}
      expressionVars={liveNode ? expressionGroups(nodes, liveNode.data.nodeType) : []}
      nodeError={liveNode?.data.configError}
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
    />
  )
  const debugContent = (
    <DebugPanel
      debug={debug}
      onStart={startTrial}
      selected={liveNode}
      nodes={nodes}
      toolParams={selectedToolParams}
      onSelectNode={focusNode}
    />
  )
  const sidePanel = <SidePanel tab={panel} onTabChange={setPanel} running={debug.running} config={configContent} debug={debugContent} />

  if (loadError) {
    return (
      <div className="flex min-h-0 flex-1 flex-col">
        <ErrorState message={loadError} />
        <div className="text-center"><Button variant="secondary" size="md" onClick={() => navigate('/workflows')}>返回工作流列表</Button></div>
      </div>
    )
  }

  const canvas = (
    <EditorCanvas containerRef={canvasRef} nodes={nodes} edges={edges} isNew={isNew} isMobile={isMobile} overlay={debug.overlay}
      onNodesChange={onNodesChange} onEdgesChange={onEdgesChange} onConnect={onConnect} onDrop={onDrop} onDelete={onDeleted}
      onSelectNode={selectNode} onSelectEdge={(edge) => { selectEdge(edge); setPanel('config') }} onPaneClick={clearSelection}
      toolbar={<CanvasToolbar canUndo={history.canUndo} canRedo={history.canRedo} canDuplicate={nodes.some((n) => n.selected)}
        onUndo={history.undo} onRedo={history.redo} onDuplicate={duplicate} onArrange={arrange} />} />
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
        onOpenDebug={() => setPanel('debug')}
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
          <div className="flex w-[340px] shrink-0 overflow-hidden rounded-xl border border-border bg-card">{sidePanel}</div>
        </div>
      )}

      <EditorSheets
        isMobile={isMobile}
        showPalette={showPalette}
        onClosePalette={() => setShowPalette(false)}
        onDragStart={onDragStart}
        onAdd={(t) => addNode(t)}
        panelTitle={liveNode ? nameOf(liveNode) : selectedEdge ? '连线配置' : panel === 'debug' ? '试运行' : null}
        panel={sidePanel}
        onClosePanel={() => { clearSelection(); setPanel('config') }}
        checklistOpen={checklistOpen}
        onChecklistOpenChange={setChecklistOpen}
        checklist={{ errors: checklist.errors, warnings: checklist.warnings, error: checklist.error, loading: checklist.loading }}
        onLocate={locateNode}
      />

      <WorkflowPublishModal
        target={showPublish ? {
          name, draftVersion: publishState.draftVersion, publishedVersion: publishState.publishedVersion, nodeCount: nodes.length,
        } : null}
        onClose={() => setShowPublish(false)}
        onPublish={onPublish}
      />
    </div>
  )
}

// 外层用 ReactFlowProvider 包裹：EditorInner 里 useReactFlow 的坐标换算等能力依赖它
export default function WorkflowEditor() {
  return <ReactFlowProvider><EditorInner /></ReactFlowProvider>
}
