import { createContext, useContext } from 'react'
import type { RunDetail, RunNodeRow } from '../../../api'

// 把一次运行的节点日志换算成"画布上每个节点现在什么状态"，画布角标、变量列表的实际字段、单节点运行的预填都从这里取。

export interface NodeState { status: string; durationMs: number | null; times: number }
export interface RunOverlay { states: Map<string, NodeState>; skipped: Set<string> }

/** 这次运行在画布上怎么显示。nodeIds 是打开这次运行时画布上的节点：跑完了还没有日志的就是没走到；之后新加的节点不算。 */
export function runOverlay(run: RunDetail, nodeIds: string[]): RunOverlay {
  const states = new Map<string, NodeState>()
  // 循环里的节点、重试过的节点会有多条日志：状态以最近一条为准，times 是一共跑了几次
  run.nodes.forEach((r) => states.set(r.node_id, { status: r.status, durationMs: r.duration_ms, times: (states.get(r.node_id)?.times ?? 0) + 1 }))
  const finished = run.status !== 'running' && run.status !== 'awaiting_review'
  return { states, skipped: new Set(finished ? nodeIds.filter((id) => !states.has(id)) : []) }
}

/** 画布上要叠加的运行状态；为 null 时画布就是普通的编辑状态。走 context：改状态只重画节点，不动编辑器里的节点数据。 */
export const RunOverlayContext = createContext<RunOverlay | null>(null)
export const useNodeState = (nodeId: string) => {
  const overlay = useContext(RunOverlayContext)
  return { state: overlay?.states.get(nodeId), skipped: !!overlay?.skipped.has(nodeId) }
}

/** 某个节点最近一次的日志 */
export const lastLog = (rows: RunNodeRow[], nodeId: string | undefined) => rows.filter((r) => r.node_id === nodeId).pop()

export function parseJson(text: string | null | undefined): unknown {
  if (text === null || text === undefined) return undefined
  try { return JSON.parse(text) } catch { return text }
}

/** 每个节点最近一次的输出；被截断的不算（半截 JSON 解析不出来，拿去预填会误导）。 */
export function nodeOutputs(rows: RunNodeRow[]): Map<string, unknown> {
  const outputs = new Map<string, unknown>()
  rows.forEach((r) => { if (r.output !== null && r.output_original_length === null) outputs.set(r.node_id, parseJson(r.output)) })
  return outputs
}

/** 按点路径取值，字符串按 JSON 解开再取；规则与后端 engine._extract_field 一致。 */
export function pickPath(value: unknown, path: string[]): unknown {
  return path.reduce<unknown>((current, key) => {
    const holder = typeof current === 'string' ? parseJson(current) : current
    return holder && typeof holder === 'object' ? (holder as Record<string, unknown>)[key] : undefined
  }, value)
}
