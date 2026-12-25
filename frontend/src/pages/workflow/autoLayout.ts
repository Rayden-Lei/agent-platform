import { branchSpec } from './edgeBranches'
import { isNote, type FlowEdgeType, type FlowNodeType } from './palette'

// 自动整理：从左到右分层排布。图只有几十个节点，下面四步就够用，不为它引入布局库。
// 1) 去掉回边（循环的回环线）得到无环图；2) 层号 = 从入口出发的最长路径；3) 层内按上游的位置排序，减少交叉；4) 逐层放置、避免重叠。

const GAP_X = 72
const GAP_Y = 32
const FALLBACK = { width: 172, height: 54 } // 还没渲染过的节点量不到尺寸

const sizeOf = (n: FlowNodeType) => ({ width: n.measured?.width ?? FALLBACK.width, height: n.measured?.height ?? FALLBACK.height })

/** 深度优先找出回边（指向当前路径上的节点），其余连线构成无环图。 */
function forwardEdges(nodes: FlowNodeType[], edges: FlowEdgeType[]): FlowEdgeType[] {
  const outgoing = new Map(nodes.map((n) => [n.id, edges.filter((e) => e.source === n.id)]))
  const state = new Map<string, 'open' | 'done'>()
  const back = new Set<string>()
  const visit = (id: string) => {
    state.set(id, 'open')
    outgoing.get(id)?.forEach((e) => {
      if (state.get(e.target) === 'open') back.add(e.id)
      else if (!state.has(e.target)) visit(e.target)
    })
    state.set(id, 'done')
  }
  // 从开始节点进入：先走到的方向算"往前"，回到走过的节点才是回边
  const ordered = [...nodes].sort((a, b) => Number(b.data.nodeType === 'start') - Number(a.data.nodeType === 'start'))
  ordered.forEach((n) => { if (!state.has(n.id)) visit(n.id) })
  const ids = new Set(nodes.map((n) => n.id))
  return edges.filter((e) => !back.has(e.id) && ids.has(e.source) && ids.has(e.target))
}

function layersOf(nodes: FlowNodeType[], edges: FlowEdgeType[]): FlowNodeType[][] {
  const incoming = new Map(nodes.map((n) => [n.id, edges.filter((e) => e.target === n.id).map((e) => e.source)]))
  const rank = new Map<string, number>()
  const rankOf = (id: string): number => {
    const known = rank.get(id)
    if (known !== undefined) return known
    const value = Math.max(-1, ...(incoming.get(id) ?? []).map(rankOf)) + 1
    rank.set(id, value)
    return value
  }
  const layers: FlowNodeType[][] = []
  nodes.forEach((n) => { (layers[rankOf(n.id)] ??= []).push(n) })
  return layers
}

/** 注释不参与分层：跟着离它最近的节点平移，整理完还贴在原来说明的地方。 */
function noteOffset(note: FlowNodeType, nodes: FlowNodeType[], positions: Map<string, { x: number; y: number }>) {
  const distance = (n: FlowNodeType) => Math.hypot(n.position.x - note.position.x, n.position.y - note.position.y)
  const near = nodes.reduce((a, b) => (distance(b) < distance(a) ? b : a))
  const to = positions.get(near.id) ?? near.position
  return { x: note.position.x + to.x - near.position.x, y: note.position.y + to.y - near.position.y }
}

/** 返回每个节点与注释的新位置（左上角坐标）。整张图从 (0, 0) 附近开始，调用方再把视口移过去。 */
export function autoLayout(items: FlowNodeType[], edges: FlowEdgeType[]): Map<string, { x: number; y: number }> {
  const nodes = items.filter((n) => !isNote(n))
  const links = forwardEdges(nodes, edges)
  const byId = new Map(nodes.map((n) => [n.id, n]))
  const centers = new Map<string, number>()
  const positions = new Map<string, { x: number; y: number }>()
  let x = 0
  for (const layer of layersOf(nodes, links)) {
    // 想放在哪：各上游中心的平均；同一个上游的多个分支按连线出现的先后错开一点，保持"成立在上、不成立在下"
    const wanted = new Map(layer.map((n) => {
      const sources = links.filter((e) => e.target === n.id)
      if (!sources.length) return [n.id, 0] as const
      const ys = sources.map((e) => {
        const siblings = links.filter((s) => s.source === e.source)
        const order = branchOrder(siblings, byId.get(e.source)).indexOf(e)
        return (centers.get(e.source) ?? 0) + (order - (siblings.length - 1) / 2) * 2
      })
      return [n.id, ys.reduce((a, b) => a + b, 0) / ys.length] as const
    }))
    const sorted = [...layer].sort((a, b) => wanted.get(a.id)! - wanted.get(b.id)!)
    // 从上往下依次放，挤不下就往下推；放完整层再整体平移，让这一层的重心回到想要的位置
    let bottom = -Infinity
    const placed = sorted.map((n) => {
      const { height } = sizeOf(n)
      const center = Math.max(wanted.get(n.id)!, bottom + GAP_Y + height / 2)
      bottom = center + height / 2
      return center
    })
    const drift = sorted.reduce((sum, n, i) => sum + placed[i] - wanted.get(n.id)!, 0) / sorted.length
    sorted.forEach((n, i) => {
      const center = placed[i] - drift
      centers.set(n.id, center)
      positions.set(n.id, { x: Math.round(x), y: Math.round(center - sizeOf(n).height / 2) })
    })
    x += Math.max(...layer.map((n) => sizeOf(n).width)) + GAP_X
  }
  if (nodes.length) items.filter(isNote).forEach((note) => positions.set(note.id, noteOffset(note, nodes, positions)))
  return positions
}

// 分支的上下顺序跟着节点上出口的顺序走
function branchOrder(edges: FlowEdgeType[], source: FlowNodeType | undefined): FlowEdgeType[] {
  const outlets = branchSpec(source?.data)?.options.map((o) => o.value) ?? []
  const rank = (e: FlowEdgeType) => (typeof e.label === 'string' ? outlets.indexOf(e.label) : -1)
  return [...edges].sort((a, b) => rank(a) - rank(b))
}
