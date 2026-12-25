import type { FlowEdgeType, FlowNodeType } from './palette'
import { nameOf } from './graphModel'
import { parseJson } from './debug/nodeStates'

// 变量选择器的数据：当前节点能引用哪些值、一个引用写的是什么意思。
// 规则与后端一致：引用解析在 engine._resolve_ref，指错的检查在 validation._check_references。

export interface VarOption { ref: string; label: string }
export interface VarGroup { key: string; title: string; options: VarOption[] }

// 这些节点运行时不产生可引用的输出（与后端 _NO_OUTPUT_TYPES 一致）
const NO_OUTPUT = ['start', 'end', 'condition', 'loop']

// 各类节点的输出是什么、有哪些固定字段
const WHOLE: Record<string, string> = {
  agent: '回答正文', tool: '返回结果', kb_retrieval: '命中的全部片段', code: 'result 的值', http: '响应正文',
  classifier: '分类结果（编号、名称与模型原话）', human_review: '审核结论与意见', parallel: '收到的输入', join: '各分支结果的合集',
}
const FIELDS: Record<string, [string, string][]> = {
  kb_retrieval: [['0.content', '第 1 条片段的正文']],
  classifier: [['name', '归到的类别名称']],
  human_review: [['decision', '结论（approved / rejected）'], ['comment', '审批意见']],
}

/** 沿连线往回走能到的全部节点，近的在前。循环体里也会包含排在后面的节点，它们从第二圈起有值。 */
export function upstreamIds(nodeId: string, edges: FlowEdgeType[]): string[] {
  const seen = new Set<string>()
  let layer = [nodeId]
  while (layer.length) {
    const next = [...new Set(edges.filter((e) => layer.includes(e.target)).map((e) => e.source))].filter((id) => !seen.has(id) && id !== nodeId)
    next.forEach((id) => seen.add(id))
    layer = next
  }
  return [...seen]
}

export const declaredVariables = (nodes: FlowNodeType[]): string[] => [...new Set(nodes
  .filter((n) => n.data.nodeType === 'start')
  .flatMap((n) => (Array.isArray(n.data.config?.variables) ? n.data.config.variables : []))
  .map((v: { name?: string }) => (v?.name || '').trim())
  .filter(Boolean))]

const ACTUAL_FIELDS_MAX = 12

/** 上次试运行里这个节点实际输出了哪些字段（列表看第一条）。工具、接口返回什么事先不知道，跑过一次就能直接点选。 */
function actualFields(output: unknown): string[] {
  const value = typeof output === 'string' ? parseJson(output) : output
  const [holder, prefix] = Array.isArray(value) ? [value[0], '0.'] : [value, '']
  if (!holder || typeof holder !== 'object' || Array.isArray(holder)) return []
  // 点号、花括号会让引用解析错位，带这些字符的字段不列
  return Object.keys(holder).filter((key) => /^[^.{}\s]+$/.test(key)).slice(0, ACTUAL_FIELDS_MAX).map((key) => prefix + key)
}

/** 当前节点可以引用的变量，按"流程输入 → 由近到远的上游节点"分组。outputs 是上次试运行各节点的实际输出。 */
export function variableGroups(nodeId: string, nodes: FlowNodeType[], edges: FlowEdgeType[], outputs: Map<string, unknown>): VarGroup[] {
  const byId = new Map(nodes.map((n) => [n.id, n]))
  const inputs = declaredVariables(nodes)
  const groups: VarGroup[] = inputs.length
    ? [{ key: 'start', title: '流程输入', options: inputs.map((name) => ({ ref: `{{start.${name}}}`, label: name })) }]
    : []
  for (const id of upstreamIds(nodeId, edges)) {
    const node = byId.get(id)
    if (!node || NO_OUTPUT.includes(node.data.nodeType)) continue
    const field = node.data.config?.output_field
    const options: VarOption[] = [{ ref: `{{${id}}}`, label: field ? `输出（已取字段 ${field}）` : WHOLE[node.data.nodeType] ?? '输出' }]
    // 节点自己配了输出字段时，输出已经是取出来的那一部分，固定字段不再适用
    if (!field) {
      FIELDS[node.data.nodeType]?.forEach(([path, label]) => options.push({ ref: `{{${id}.${path}}}`, label }))
      if (node.data.nodeType === 'join') {
        edges.filter((e) => e.target === id).forEach((e) => {
          const from = byId.get(e.source)
          if (from) options.push({ ref: `{{${id}.${from.id}}}`, label: `${nameOf(from)} 的结果` })
        })
      }
    }
    for (const path of actualFields(outputs.get(id))) {
      const ref = `{{${id}.${path}}}`
      if (!options.some((o) => o.ref === ref)) options.push({ ref, label: `字段 ${path}` })
    }
    groups.push({ key: id, title: nameOf(node), options })
  }
  return groups
}

/** 条件表达式里能用的名字（后端 _eval_condition 的环境）：不是 {{}} 引用，直接写进表达式。 */
export function expressionGroups(nodes: FlowNodeType[], nodeType: string): VarGroup[] {
  const inputs = declaredVariables(nodes)
  return [
    {
      key: 'context', title: '当前值',
      options: [
        { ref: 'output', label: '上一个节点的输出' },
        { ref: 'input', label: '流程的主输入' },
        ...(nodeType === 'loop' ? [{ ref: 'loop_index', label: '第几次经过这个循环节点' }] : []),
      ],
    },
    ...(inputs.length ? [{ key: 'vars', title: '流程输入', options: inputs.map((name) => ({ ref: `vars['${name}']`, label: name })) }] : []),
  ]
}

/** 把一个引用翻译成人话，写在输入框下面。不是引用（普通文本、还没写完的）返回 null。 */
export function describeRef(value: string | undefined, nodes: FlowNodeType[]): { text: string; broken: boolean } | null {
  const matched = /^\{\{\s*([^{}]+?)\s*\}\}$/.exec((value ?? '').trim())
  if (!matched) return null
  const [first, ...rest] = matched[1].split('.')
  const path = rest.length ? ` · ${rest.join('.')}` : ''
  if (first === 'input') return { text: `流程的主输入${path}`, broken: false }
  if (first === 'output') return { text: `上一个节点的输出${path}`, broken: false }
  if (first === 'start') {
    const name = rest[0]
    if (!name) return { text: '全部流程输入', broken: false }
    return declaredVariables(nodes).includes(name) ? { text: `流程输入${path}`, broken: false } : { text: `开始节点没有声明 ${name}`, broken: true }
  }
  const node = nodes.find((n) => n.id === first)
  return node ? { text: `${nameOf(node)} 的输出${path}`, broken: false } : { text: '引用的节点已经不在图里', broken: true }
}
