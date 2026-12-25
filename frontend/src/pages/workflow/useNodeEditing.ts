import { useState, type RefObject } from 'react'
import type { ToolParameters } from '../../api'
import { branchSpec } from './edgeBranches'
import { buildDetail, degreeOf, isNote, type DetailNames, type FlowEdgeType, type FlowNodeType } from './palette'
import { collectNodeConfig, configToFormValues, type NodeFormValues } from './NodeConfigForm'

// 编辑器的"选中 + 节点配置编辑"逻辑：从 WorkflowEditor 拆出（主文件有 300 行上限）。
// 行为不变：节点配置随改随写回，校验不过时字段标红、节点上记下错误与表单原文，
// config 保持上一次合法的值，保存与试运行会被拦下。

// 算节点摘要与收集工具参数要用的下拉数据。
// 工具的参数声明依赖"当前选中的工具"，而选中状态又来自本 hook —— 存在循环依赖，
// 所以由编辑器持有这个 ref 并在每次渲染后写入最新值，本 hook 只读不算。
export interface NodeLookups {
  names: DetailNames
  toolParams: ToolParameters | undefined
}

interface Args {
  edges: FlowEdgeType[]
  setNodes: (update: (prev: FlowNodeType[]) => FlowNodeType[]) => void
  setEdges: (update: (prev: FlowEdgeType[]) => FlowEdgeType[]) => void
  lookupsRef: RefObject<NodeLookups>
}

export function useNodeEditing({ edges, setNodes, setEdges, lookupsRef }: Args) {
  // 当前选中的节点/连线：两者互斥，决定右侧配置面板展示什么
  const [selectedNode, setSelectedNode] = useState<FlowNodeType | null>(null)
  const [selectedEdge, setSelectedEdge] = useState<FlowEdgeType | null>(null)
  // 节点配置表单的值（受控）：与选中节点一一对应
  const [nodeValues, setNodeValues] = useState<NodeFormValues>(() => configToFormValues({}))
  const [nodeErrorField, setNodeErrorField] = useState<string | null>(null)
  // 连线分支值（条件 true/false、循环 loop/exit）的输入框内容，与选中连线的 label 同步
  const [edgeLabel, setEdgeLabel] = useState('')

  const clearSelection = () => { setSelectedNode(null); setSelectedEdge(null) }

  // 选中节点并回填表单值。上次改出错的节点回填出错时的原文，不拿旧 config 盖掉没改完的内容。
  // 注释直接在画布上改字，没有配置可填：点它等于收起配置面板
  const selectNode = (node: FlowNodeType) => {
    if (isNote(node)) { clearSelection(); return }
    setSelectedNode(node)
    setSelectedEdge(null)
    setNodeErrorField(node.data.errorField ?? null)
    setNodeValues(node.data.formDraft ?? configToFormValues(node.data.config))
  }

  // 点击连线：编辑分支值（label）；点击空白处取消所有选中
  const selectEdge = (edge: FlowEdgeType) => {
    setSelectedEdge(edge)
    setSelectedNode(null)
    setEdgeLabel(typeof edge.label === 'string' ? edge.label : '')
  }

  // 节点配置随改随写回（此前要点"应用配置"，不点就悄悄丢，docs/15 2.3 第 19 条）。
  // 校验不过：字段标红，节点上记下错误与表单原文，config 保持上一次合法的值，保存与测试运行会被拦下
  const onNodeChange = (patch: Partial<NodeFormValues>) => {
    if (!selectedNode) return
    const next = { ...nodeValues, ...patch }
    setNodeValues(next)
    const nid = selectedNode.id
    const { names, toolParams } = lookupsRef.current
    const collected = collectNodeConfig(selectedNode.data.nodeType, next, selectedNode.data.nodeType === 'tool' ? toolParams : undefined)
    if ('error' in collected) {
      setNodeErrorField(collected.field)
      setNodes((nds) => nds.map((n) => (n.id === nid ? { ...n, data: { ...n.data, configError: collected.error, errorField: collected.field, formDraft: next } } : n)))
      return
    }
    setNodeErrorField(null)
    const detail = buildDetail(selectedNode.data.nodeType, collected.config, names, degreeOf(nid, edges))
    setNodes((nds) => nds.map((n) => (n.id === nid ? { ...n, data: { ...n.data, config: collected.config, detail, configError: undefined, errorField: undefined, formDraft: undefined } } : n)))
    if (selectedNode.data.nodeType === 'classifier') {
      // 删掉一个类别，它的出口没了，那条线也要跟着删，否则保存会被"指向已经删掉的类别"拦下
      const values = branchSpec({ nodeType: 'classifier', config: collected.config })?.options.map((o) => o.value) ?? []
      const orphan = (e: FlowEdgeType) => e.source === nid && typeof e.label === 'string' && !values.includes(e.label)
      setEdges((eds) => (eds.some(orphan) ? eds.filter((e) => !orphan(e)) : eds))
    }
  }

  // 分支值随输入写回连线 label（条件分支为 true/false，循环分支为 loop/exit）
  const changeEdgeLabel = (value: string) => {
    setEdgeLabel(value)
    if (selectedEdge) setEdges((eds) => eds.map((e) => (e.id === selectedEdge.id ? { ...e, label: value || undefined } : e)))
  }

  return {
    selectedNode, selectedEdge, nodeValues, nodeErrorField, edgeLabel,
    setNodeValues, selectNode, selectEdge, clearSelection, onNodeChange, changeEdgeLabel,
  }
}

// 编辑器持有的 lookups ref 的初始值（编辑器在每次渲染后写入最新值）
export const emptyLookups: NodeLookups = { names: { agents: [], kbs: [] }, toolParams: undefined }
