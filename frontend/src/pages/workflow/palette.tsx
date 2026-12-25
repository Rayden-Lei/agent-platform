import type { DragEvent, ReactNode } from 'react'
import type { Edge, Node } from '@xyflow/react'
import { CirclePlay, CircleStop, Bot, Wrench, GitBranch, BookOpen, Code, Globe, Repeat, UserCheck, Split, Merge, Tags } from 'lucide-react'
import type { NodeFormValues } from './NodeConfigForm'
import type { WorkflowGraph, WorkflowVariableDecl } from '../../api'

// 工作流编辑器的节点库常量、节点摘要、画布 ↔ 后端 graph 的序列化。
// 画布数据与后端契约的映射：节点 {id, type, config, position}，连线 {from, to, when}，注释 {id, text, position, width, height}。

export interface PaletteItem {
  type: string
  label: string
  color: string
  icon: ReactNode
  description: string
}

// 画布节点的 data：节点库里的外观（label/color/icon/description）+ 业务节点类型 + 后端存的 config + 画布摘要。
// 表单校验不过时把原因与表单原文也挂在这里（画布上标红，保存与测试运行被拦下）。
export interface FlowNodeData extends Record<string, unknown> {
  nodeType: string
  title?: string // 用户起的名字（docs/15 WF-08），图内不重名；存量图没有，界面退回显示 label
  config: Record<string, any>
  detail: string
  label?: string
  color?: string
  icon?: ReactNode
  description?: string
  configError?: string
  errorField?: string
  formDraft?: NodeFormValues
  text?: string // 只有注释有
}

// ReactFlow 自定义节点：'flow' 是流程里的节点，'note' 是写给人看的注释，与 FlowNode.tsx 注册的 nodeTypes 键一一对应。
// 画布状态、事件回调都按它取类型，避免把节点推成 never
export type FlowNodeType = Node<FlowNodeData, 'flow' | 'note'>

/** 注释只在画布上：不算流程节点，不能连线，也没有配置面板。 */
export const isNote = (node: { type?: string }) => node.type === 'note'

// 画布连线：label 为分支值（true/false、loop/exit、类别编号……），并行出边没有 label
export type FlowEdgeType = Edge

export const PALETTE: PaletteItem[] = [
  // 图标统一走 16px 线框（lucide 默认 stroke），与侧栏菜单同一套视觉；颜色只保留类型区分，
  // 不再给图标铺色块——色块会把"拖拽源"渲染得像画布上的节点本身
  { type: 'start', label: '开始', color: '#15803d', icon: <CirclePlay />, description: '流程入口' },
  { type: 'end', label: '结束', color: '#b91c1c', icon: <CircleStop />, description: '流程出口' },
  { type: 'agent', label: '智能体', color: '#1e40af', icon: <Bot />, description: '调用智能体' },
  { type: 'tool', label: '工具', color: '#0e7490', icon: <Wrench />, description: '调用工具' },
  { type: 'condition', label: '条件', color: '#b45309', icon: <GitBranch />, description: '条件分支' },
  { type: 'classifier', label: '问题分类', color: '#be185d', icon: <Tags />, description: '让模型判断属于哪一类，各走各的分支' },
  { type: 'kb_retrieval', label: '知识库检索', color: '#0d9488', icon: <BookOpen />, description: '检索知识库' },
  { type: 'code', label: '代码执行', color: '#334155', icon: <Code />, description: '执行 Python' },
  { type: 'http', label: 'HTTP 请求', color: '#2563eb', icon: <Globe />, description: '调用接口' },
  { type: 'loop', label: '循环', color: '#0891b2', icon: <Repeat />, description: '按次数/条件循环' },
  { type: 'human_review', label: '人工审核', color: '#d97706', icon: <UserCheck />, description: '暂停等待人工确认' },
  { type: 'parallel', label: '并行', color: '#7c3aed', icon: <Split />, description: '扇出多条分支并发执行' },
  { type: 'join', label: '汇聚', color: '#6d28d9', icon: <Merge />, description: '等待全部分支完成' },
]

export const paletteOf = (type: string) => PALETTE.find((p) => p.type === type)

// 类型色按浅色底挑的，直接用在深色主题上会糊成一团；掺一点正文色，浅底变深、深底变亮，两边都看得清
export const toneOf = (color?: string) => (color ? `color-mix(in oklab, ${color} 72%, var(--fg))` : 'var(--fg-muted)')

// 支持 input_ref / output_field 通用配置的节点类型；join 只有 output_field，parallel / start / end 无配置
export const REF_CONFIGURABLE = ['agent', 'tool', 'kb_retrieval', 'code', 'http', 'human_review', 'loop', 'condition']

export interface NodeDegree { inbound: number; outbound: number }

// 生成节点摘要文案：根据节点类型与已保存的 config 提炼一行说明（如智能体名/URL/循环次数），
// 让画布上不开配置面板也能看出每个节点在干什么；并行 / 汇聚的摘要来自连线数量
// 智能体与知识库按编号查名称；选了但查不到（已删除，或不在已加载的选项里）显示编号，别说成"未选择"
export interface DetailNames { agents: { id: number; name: string }[]; kbs: { id: number; name: string }[] }
const named = (rows: { id: number; name: string }[], id: number, what: string) => rows.find((r) => r.id === id)?.name ?? `${what} #${id}`

export function buildDetail(nodeType: string, config: any, names: DetailNames, degree?: NodeDegree): string {
  if (nodeType === 'agent') return config.agent_id ? named(names.agents, config.agent_id, '智能体') : '未选择智能体'
  if (nodeType === 'tool') return config.tool_name || '未选择工具'
  if (nodeType === 'condition') return config.expression || '未设表达式'
  if (nodeType === 'classifier') return config.model_id ? `${config.classes?.length ?? 0} 个类别` : '未选择模型'
  if (nodeType === 'kb_retrieval') return config.kb_id ? named(names.kbs, config.kb_id, '知识库') : '未选择知识库'
  if (nodeType === 'code') return String(config.code || '').split('\n').find((line) => line.trim())?.trim() || '未填写代码'
  if (nodeType === 'http') return config.url || '未配置URL'
  if (nodeType === 'loop') return config.expression ? '条件循环' : '循环 ' + (config.count || 1) + ' 次'
  if (nodeType === 'human_review') return config.instruction || ''
  if (nodeType === 'parallel') return (degree?.outbound || 0) + ' 条分支'
  if (nodeType === 'join') return (degree?.inbound || 0) + ' 条入边'
  return ''
}

export function degreeOf(nodeId: string, edges: FlowEdgeType[]): NodeDegree {
  return { inbound: edges.filter((e) => e.target === nodeId).length, outbound: edges.filter((e) => e.source === nodeId).length }
}

// 把画布序列化成与保存 / 测试运行一致的 graph；边的 label 即后端的 when（并行出边没有 when）
export function toGraph(nodes: FlowNodeType[], edges: FlowEdgeType[]): WorkflowGraph {
  const notes = nodes.filter(isNote)
  return {
    nodes: nodes.filter((n) => !isNote(n)).map((n) => ({ id: n.id, type: n.data.nodeType, title: n.data.title?.trim() || undefined, config: n.data.config, position: n.position })),
    edges: edges.map((e) => ({ from: e.source, to: e.target, when: typeof e.label === 'string' ? e.label || undefined : undefined })),
    ...(notes.length ? { notes: notes.map((n) => ({ id: n.id, text: n.data.text ?? '', position: n.position, width: n.width, height: n.height })) } : {}),
  }
}

// 开始节点声明的输入变量：测试运行区按它生成输入框（画布上改了声明，测试区立刻跟着变）。
// 多个开始节点时取第一个"有声明"的：画布上多拖了一个空开始节点不该让已声明的表单突然变空
export function startVariablesOf(nodes: FlowNodeType[]): WorkflowVariableDecl[] {
  const starts = nodes.filter((n) => n.data.nodeType === 'start')
  const start = starts.find((n) => Array.isArray(n.data.config?.variables) && n.data.config.variables.length) ?? starts[0]
  const rows = start?.data.config?.variables
  if (!Array.isArray(rows)) return []
  return rows
    .filter((v: any) => (v?.name || '').trim())
    .map((v: any) => ({ name: String(v.name).trim(), type: v.type || 'text', description: v.description || '', default: v.default ?? null, required: v.default === undefined || v.default === '' || v.default === null }))
}

// 节点库列表：一行一个、扁平排列（2026-11-05 改版）。
// 之前是"彩色大方块 + 主标题 + 灰色副标题"的两行卡片，12 个节点在 320px 宽的栏里要滚一屏半，
// 而这里只是拖拽源，信息密度比留白重要。现在高度 30px、单行、图标用细线条不着底块，
// 副标题（流程入口 / 调用工具）只在悬停时以 title 提示给出。
// 拖拽建节点（dragstart 时把类型写入 dataTransfer），也可以点击添加到画布中央 ——
// 触屏上拖不了，移动端只能靠点击（docs/15 WF-01）
export function PaletteList({ onDragStart, onAdd }: { onDragStart: (event: DragEvent<HTMLDivElement>, type: string) => void; onAdd: (type: string) => void }) {
  return (
    <div className="flex flex-col gap-0.5">
      <div className="px-2 pb-1.5 text-[11px] font-medium" style={{ color: 'var(--fg-subtle)' }}>节点库</div>
      {PALETTE.map((p) => (
        <div
          key={p.type}
          draggable
          onDragStart={(e) => onDragStart(e, p.type)}
          onClick={() => onAdd(p.type)}
          role="button"
          tabIndex={0}
          title={p.description}
          onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onAdd(p.type) } }}
          className="flex cursor-grab items-center gap-2 rounded-md px-2 py-[5px] text-[12.5px] transition-colors hover:bg-accent active:cursor-grabbing"
          style={{ color: 'var(--fg-muted)' }}
        >
          <span className="flex size-[15px] shrink-0 items-center justify-center [&>svg]:size-[14px]" style={{ color: toneOf(p.color) }}>{p.icon}</span>
          <span className="truncate">{p.label}</span>
        </div>
      ))}
      <div className="mt-2 px-2 text-[11px] leading-snug" style={{ color: 'var(--fg-subtle)' }}>拖入或点击添加</div>
    </div>
  )
}
