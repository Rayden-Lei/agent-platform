import { Handle, Position, type NodeProps, type NodeTypes } from '@xyflow/react'
import { toneOf, type FlowNodeType } from './palette'
import { branchSpec } from './edgeBranches'
import { nameOf } from './graphModel'
import NoteNode from './NoteNode'
import { formatDuration } from '../../utils/time'
import NodeStatusIcon, { nodeStatusColor } from './debug/NodeStatusIcon'
import { useNodeState, type NodeState } from './debug/nodeStates'

// 自定义节点渲染：左侧类型色图标 + 名称 / 摘要，左边一个入口、右边一个出口。
// 有分支的节点（条件 / 分类 / 循环 / 审核 / 配了失败分支的动作节点）下半部分每个分支一行、各有自己的出口：
// 从哪个出口拉线就是哪个分支，不用连完再去右侧面板选分支值（docs/15 WF-20）。
// 2026-11-05 改版：图标不再铺实色圆角块（画布上一排彩色方块很吵），改成细线图标 + 类型色。
// 选中加粗边框 + 阴影，配置有误（data.configError）时红框并在摘要处写原因。
const handleStyle = (color: string) => ({ width: 9, height: 9, background: 'var(--bg-elev)', border: '1.5px solid ' + color })

// 看某次运行时叠在节点右上角：什么状态、用了多久，循环里的节点再写跑了几次
function RunBadge({ state }: { state: NodeState }) {
  const facts = [formatDuration(state.durationMs, ''), state.times > 1 && `×${state.times}`].filter(Boolean).join(' ')
  return (
    <span
      className="absolute -top-2.5 right-2 flex h-5 items-center gap-1 rounded-full border bg-card px-1.5 text-[10.5px] tabular-nums text-muted-foreground"
      style={{ borderColor: nodeStatusColor(state.status) }}
    >
      <NodeStatusIcon status={state.status} className="size-3" />{facts}
    </span>
  )
}

export function FlowNode({ id, data, selected }: NodeProps<FlowNodeType>) {
  const color = toneOf(data.color)
  const { state, skipped } = useNodeState(id)
  const failed = !!data.configError || state?.status === 'failed'
  const border = failed ? '1.5px solid var(--danger)' : selected ? '1.5px solid ' + color : '1px solid var(--border-strong)'
  const outlets = branchSpec(data)?.options
  // 开始没有入口、结束没有出口：连接点不显示也不能拉线，但保留下来，旧图里画错的连线仍看得见、删得掉
  const hidden = { opacity: 0, pointerEvents: 'none' as const }
  return (
    <div
      title={data.description ? `${data.label}：${data.description}` : data.label}
      style={{
        background: 'var(--bg-elev)',
        border,
        borderRadius: 8,
        boxShadow: selected ? '0 4px 14px rgba(15,23,42,0.12)' : '0 1px 3px rgba(15,23,42,0.06)',
        width: 172, // 定宽：随内容变的话，排好的图填完配置就会叠到旁边的节点上
        cursor: 'pointer',
        opacity: skipped ? 0.45 : 1, // 这次运行没有走到它
      }}
    >
      {state && <RunBadge state={state} />}
      <div className="relative flex items-center gap-2 px-2.5 py-2">
        <span className="flex shrink-0 items-center justify-center [&>svg]:size-[15px]" style={{ color }}>{data.icon}</span>
        <div className="min-w-0">
          <div className="truncate text-[12.5px] font-medium leading-tight" style={{ color: 'var(--fg)' }}>{nameOf({ data })}</div>
          {(data.configError || data.detail) && (
            <div className="mt-0.5 truncate text-[11px]" style={{ color: data.configError ? 'var(--danger)' : 'var(--fg-subtle)' }}>
              {data.configError || data.detail}
            </div>
          )}
        </div>
        <Handle type="target" position={Position.Left} isConnectable={data.nodeType !== 'start'} style={{ ...handleStyle(color), ...(data.nodeType === 'start' ? hidden : {}) }} />
        {!outlets && <Handle type="source" position={Position.Right} isConnectable={data.nodeType !== 'end'} style={{ ...handleStyle(color), ...(data.nodeType === 'end' ? hidden : {}) }} />}
      </div>
      {outlets && (
        <div className="border-t border-border py-0.5">
          {outlets.map((o) => (
            <div key={o.value} className="relative flex h-[22px] items-center justify-end pl-6 pr-3 text-[11px]" style={{ color: 'var(--fg-muted)' }}>
              <span className="truncate" title={o.outlet}>{o.outlet}</span>
              <Handle type="source" id={o.value} position={Position.Right} style={handleStyle(color)} />
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

// 按 ReactFlow 要求的 NodeTypes 形状标注：自定义节点组件收到的 props 是 NodeProps 的超集
export const nodeTypes: NodeTypes = { flow: FlowNode, note: NoteNode }
