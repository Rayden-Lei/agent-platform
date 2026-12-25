import { useCallback, useEffect, useReducer, useRef } from 'react'
import { toGraph, type FlowEdgeType, type FlowNodeType } from './palette'

// 画布的撤销 / 重做（docs/15 WF-20）。只认图的内容（与保存的是同一份序列化），选中、尺寸测量这些变化不算一步。
// 连续的改动合并成一步：拖动节点、在输入框里打字都是一串变化，停下来 400ms 才记。
const LIMIT = 50
const SETTLE_MS = 400

interface Snapshot { key: string; nodes: FlowNodeType[]; edges: FlowEdgeType[] }

interface Args {
  nodes: FlowNodeType[]
  edges: FlowEdgeType[]
  setNodes: (nodes: FlowNodeType[]) => void
  setEdges: (edges: FlowEdgeType[]) => void
  loadSeq: number // 每从服务端加载一次草稿就 +1：加载不是编辑，历史从头记
  onRestore: (nodes: FlowNodeType[]) => void // 撤销之后右侧面板要换成恢复后的内容
}

export function useGraphHistory({ nodes, edges, setNodes, setEdges, loadSeq, onRestore }: Args) {
  const past = useRef<Snapshot[]>([])
  const future = useRef<Snapshot[]>([])
  const present = useRef<Snapshot | null>(null)
  const latest = useRef<Snapshot>({ key: '', nodes, edges })
  const [, refresh] = useReducer((n: number) => n + 1, 0) // 历史在 ref 里，变了要让按钮的可用状态跟着变

  useEffect(() => {
    past.current = []
    future.current = []
    present.current = null
    refresh()
  }, [loadSeq])

  const commit = useCallback(() => {
    if (!present.current || latest.current.key === present.current.key) return
    past.current = [...past.current, present.current].slice(-LIMIT)
    future.current = []
    present.current = latest.current
    refresh()
  }, [])

  useEffect(() => {
    latest.current = { key: JSON.stringify(toGraph(nodes, edges)), nodes, edges }
    if (!present.current || latest.current.key === present.current.key) {
      present.current = latest.current
      return
    }
    const timer = setTimeout(commit, SETTLE_MS)
    return () => clearTimeout(timer)
  }, [nodes, edges, loadSeq, commit])

  const step = (from: { current: Snapshot[] }, to: { current: Snapshot[] }) => {
    commit() // 刚改完就按撤销：先把这一步记下来，否则会连上一步一起撤掉
    const target = from.current[from.current.length - 1]
    if (!target || !present.current) return
    from.current = from.current.slice(0, -1)
    to.current = [...to.current, present.current]
    const restored = target.nodes.map((n) => ({ ...n, selected: false, dragging: false }))
    present.current = { ...target, nodes: restored }
    setNodes(restored)
    setEdges(target.edges.map((e) => ({ ...e, selected: false })))
    onRestore(restored)
    refresh()
  }

  return {
    undo: () => step(past, future),
    redo: () => step(future, past),
    canUndo: past.current.length > 0,
    canRedo: future.current.length > 0,
  }
}
