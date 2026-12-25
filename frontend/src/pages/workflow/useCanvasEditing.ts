import { useCallback } from 'react'
import type { Connection, XYPosition } from '@xyflow/react'
import { toast } from 'sonner'
import { autoLayout } from './autoLayout'
import { branchSpec, isExclusiveBranch, newQuestionClass } from './edgeBranches'
import { nameOf, newEdgeId, newNodeId, noteNode, remapRefs, titlesOf, uniqueTitle } from './graphModel'
import { buildDetail, isNote, paletteOf, type FlowEdgeType, type FlowNodeType } from './palette'

// 画布上的编辑动作（docs/15 WF-20）：添加节点与注释、连线、复制粘贴、自动整理。状态都在编辑器里，这里只改节点与连线。

interface Args {
  nodes: FlowNodeType[]
  edges: FlowEdgeType[]
  setNodes: (update: (prev: FlowNodeType[]) => FlowNodeType[]) => void
  setEdges: (update: (prev: FlowEdgeType[]) => FlowEdgeType[]) => void
  viewportCenter: () => XYPosition
  selectNode: (node: FlowNodeType) => void
  fitAll: () => void
}

const NOTES_MAX = 50 // 与后端 validation.MAX_GRAPH_NOTES 一致

// 分类节点一放上来就带两个空类别：出口立刻可见、可以先连线再填名字
const initialConfig = (type: string) => (type === 'classifier' ? { classes: [newQuestionClass(), newQuestionClass()] } : {})

// 剪贴板放在模块里：打开另一个工作流后还能粘贴过去
let clipboard: { nodes: FlowNodeType[]; edges: FlowEdgeType[]; pasted: number } | null = null

export function useCanvasEditing({ nodes, edges, setNodes, setEdges, viewportCenter, selectNode, fitAll }: Args) {
  const addNode = (type: string, position?: XYPosition) => {
    const palette = paletteOf(type)
    if (!palette) return
    const config = initialConfig(type)
    const node: FlowNodeType = {
      id: newNodeId(nodes), type: 'flow', position: position ?? viewportCenter(), selected: true,
      data: { ...palette, nodeType: type, title: uniqueTitle(palette.label, titlesOf(nodes)), config, detail: buildDetail(type, config, { agents: [], kbs: [] }) },
    }
    setNodes((prev) => [...prev.map((n) => (n.selected ? { ...n, selected: false } : n)), node])
    selectNode(node) // 加完就能在右侧填配置，不用再点一下
  }

  const addNote = () => {
    if (nodes.filter(isNote).length >= NOTES_MAX) { toast.error(`一张图最多放 ${NOTES_MAX} 条注释`); return }
    const note = { ...noteNode({ id: newNodeId(nodes), text: '', position: viewportCenter() }), selected: true }
    setNodes((prev) => [...prev.map((n) => (n.selected ? { ...n, selected: false } : n)), note])
    selectNode(note)
  }

  // 从哪个出口拉线就是哪个分支。一个分支只能有一条线：已经连过的改连到新节点，而不是留两条等保存时报错
  const onConnect = useCallback((conn: Connection) => {
    const source = nodes.find((n) => n.id === conn.source)
    const target = nodes.find((n) => n.id === conn.target)
    if (!source || !target) return
    if (source.id === target.id) { toast.error('不能连到自己'); return }
    const type = source.data.nodeType
    const branches = branchSpec(source.data)?.options
    const when = branches ? conn.sourceHandle ?? undefined : undefined
    if (edges.some((e) => e.source === source.id && e.target === target.id && (e.label || undefined) === when)) return
    const siblings = edges.filter((e) => e.source === source.id)
    const replaced = branches && when && isExclusiveBranch(type, when, siblings.map((e) => String(e.label ?? '')))
      ? siblings.filter((e) => (e.label || branches[0].value) === when)
      : []
    setEdges((prev) => [...prev.filter((e) => !replaced.some((r) => r.id === e.id)), { id: newEdgeId(), source: source.id, target: target.id, label: when }])
    if (replaced.length) toast.info(`一个分支只能连一条线，已改连到「${nameOf(target)}」`)
  }, [nodes, edges, setEdges])

  // 复制画布上选中的节点，以及它们之间的连线
  const copySelected = (): boolean => {
    const picked = nodes.filter((n) => n.selected)
    if (!picked.length) return false
    const ids = new Set(picked.map((n) => n.id))
    clipboard = { nodes: picked, edges: edges.filter((e) => ids.has(e.source) && ids.has(e.target)), pasted: 0 }
    return true
  }

  const paste = (): boolean => {
    if (!clipboard) return false
    clipboard.pasted += 1
    const offset = 40 * clipboard.pasted
    const ids = new Map<string, string>()
    const titles = titlesOf(nodes)
    const copies = clipboard.nodes.map((n) => {
      const id = newNodeId([...nodes, ...[...ids.values()].map((v) => ({ id: v }))])
      ids.set(n.id, id)
      const title = isNote(n) ? undefined : uniqueTitle(nameOf(n), titles)
      if (title) titles.push(title)
      return { ...n, id, selected: true, dragging: false, position: { x: n.position.x + offset, y: n.position.y + offset }, data: { ...n.data, title } }
    })
    // 组内的变量引用跟着指向副本；引用组外节点的保持原样
    const linked = copies.map((n) => ({ ...n, data: { ...n.data, config: remapRefs(n.data.config, ids), formDraft: undefined, configError: undefined, errorField: undefined } }))
    const links = clipboard.edges.map((e) => ({ ...e, id: newEdgeId(), selected: false, source: ids.get(e.source)!, target: ids.get(e.target)! }))
    setNodes((prev) => [...prev.map((n) => (n.selected ? { ...n, selected: false } : n)), ...linked])
    setEdges((prev) => [...prev, ...links])
    if (linked.length === 1) selectNode(linked[0])
    return true
  }

  const arrange = () => {
    if (!nodes.length) return
    const positions = autoLayout(nodes, edges)
    setNodes((prev) => prev.map((n) => ({ ...n, position: positions.get(n.id) ?? n.position })))
    fitAll()
  }

  return { addNode, addNote, onConnect, copySelected, paste, duplicate: () => copySelected() && paste(), arrange }
}
