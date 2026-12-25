import { MarkerType, type XYPosition } from '@xyflow/react'
import type { WorkflowGraph } from '../../api'
import { branchSpec } from './edgeBranches'
import { paletteOf, type FlowEdgeType, type FlowNodeType } from './palette'

// 画布 ↔ 后端 graph 的换算，以及节点编号、名称的生成规则。纯函数，不碰组件状态。

// 名称上限与后端 validation.NODE_TITLE_MAX 一致
export const NODE_TITLE_MAX = 32

/** 界面上怎么称呼一个节点：起了名字用名字，没起名字用类型名（存量图的节点都没有名字）。 */
export const nameOf = (node: { data: { title?: string; label?: string } }) => node.data.title?.trim() || node.data.label || '节点'

const randomId = () => Math.random().toString(36).slice(2, 10)

/** 新节点编号。编号会写进变量引用，不能含点号与花括号；不用时间戳，粘贴多个节点时同一毫秒会撞号。 */
export function newNodeId(nodes: { id: string }[]): string {
  let id = 'node_' + randomId()
  while (nodes.some((n) => n.id === id)) id = 'node_' + randomId()
  return id
}

export const newEdgeId = () => 'edge_' + randomId()

/** 图里还没人用的名字：「智能体」「智能体 2」「智能体 3」……。复制出来的「智能体 2」接着往后数，不变成「智能体 2 2」。 */
export function uniqueTitle(base: string, taken: Iterable<string>): string {
  const used = new Set(taken)
  if (!used.has(base)) return base
  const stem = base.replace(/ \d+$/, '')
  for (let i = 2; ; i += 1) {
    const suffix = ` ${i}`
    const title = stem.slice(0, NODE_TITLE_MAX - suffix.length) + suffix
    if (!used.has(title)) return title
  }
}

export const titlesOf = (nodes: FlowNodeType[]) => nodes.map((n) => n.data.title?.trim() || '').filter(Boolean)

/** 名称的问题：与别的节点重名（保存会被后端拦下）。没问题返回 undefined。 */
export function titleProblem(node: FlowNodeType, nodes: FlowNodeType[]): string | undefined {
  const title = node.data.title?.trim()
  if (!title) return undefined
  return nodes.some((n) => n.id !== node.id && n.data.title?.trim() === title) ? `已有别的节点叫「${title}」` : undefined
}

/** 画布注释（docs/15 WF-20）→ React Flow 节点。垫在流程节点下面，只能拖顶上那条，框里是文字编辑区。 */
export const noteNode = (note: { id: string; text: string; position?: XYPosition; width?: number; height?: number }): FlowNodeType => ({
  id: note.id, type: 'note', position: { x: note.position?.x ?? 80, y: note.position?.y ?? 80 },
  width: note.width ?? 220, height: note.height ?? 110, zIndex: -1, dragHandle: '.note-handle',
  data: { nodeType: 'note', label: '注释', config: {}, detail: '', text: note.text },
})

/** 后端 graph → 画布节点与连线：外观按类型从节点库取，摘要由 useNodeDetails 在选项就绪后生成。 */
export function fromGraph(graph: WorkflowGraph | undefined): { nodes: FlowNodeType[]; edges: FlowEdgeType[] } {
  return {
    nodes: [...(graph?.nodes || []).map((n): FlowNodeType => ({
      id: n.id, type: 'flow', position: { x: n.position?.x ?? 80, y: n.position?.y ?? 80 },
      data: { ...paletteOf(n.type), nodeType: n.type, title: n.title || undefined, config: n.config || {}, detail: '' },
    })), ...(graph?.notes || []).map(noteNode)],
    // 连线的 label 对应后端的 when（分支值）
    edges: (graph?.edges || []).map((e, i) => ({ id: 'e' + i, source: e.from, target: e.to, label: e.when || undefined })),
  }
}

// 哪些节点有分支出口、各有哪些分支值：连线该从哪个出口出来只取决于它。拖动节点时它不变，连线就不必跟着重算
export const outletSignature = (nodes: FlowNodeType[]) =>
  JSON.stringify(nodes.flatMap((n) => { const spec = branchSpec(n.data); return spec ? [[n.id, spec.options.map((o) => o.value)]] : [] }))

// 连线外观：编辑器与只读预览共用
export const EDGE_OPTIONS = {
  style: { stroke: 'var(--border-strong)', strokeWidth: 1.5 },
  markerEnd: { type: MarkerType.ArrowClosed, color: 'var(--border-strong)' },
}

/** 给连线配上出口：分支值只存在 label 里（唯一依据），这里换算成 sourceHandle。
 * 出口旁边已经写了分支名，线上不再重复显示；分支值不在可选范围内的（旧图里拼错的）照原样标出来。 */
export function withOutlets(edges: FlowEdgeType[], signature: string): FlowEdgeType[] {
  const outlets = new Map(JSON.parse(signature) as [string, string[]][])
  return edges.map((e) => {
    const values = outlets.get(e.source)
    // 来源节点没有分支：把「失败时走失败分支」关掉以后，成功那条线上会留着 ok，不影响执行，不显示
    if (!values) return e.label === 'ok' ? { ...e, label: undefined } : e
    const when = typeof e.label === 'string' && e.label ? e.label : values[0]
    const known = values.includes(when)
    return {
      ...e,
      sourceHandle: known ? when : values[0],
      label: known ? undefined : e.label,
      ...(when === 'error' || when === 'rejected' ? { style: { ...EDGE_OPTIONS.style, strokeDasharray: '5 4' } } : {}),
    }
  })
}

const REF = /\{\{\s*([^{}.\s]+)/g

/** 把配置里对旧编号的引用换成新编号（粘贴一组节点时，组内的引用要跟着指向副本）。 */
export function remapRefs<T>(value: T, ids: Map<string, string>): T {
  if (typeof value === 'string') return value.replace(REF, (all, id: string) => (ids.has(id) ? all.replace(id, ids.get(id)!) : all)) as T
  if (Array.isArray(value)) return value.map((v) => remapRefs(v, ids)) as T
  if (value && typeof value === 'object') return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, remapRefs(v, ids)])) as T
  return value
}
