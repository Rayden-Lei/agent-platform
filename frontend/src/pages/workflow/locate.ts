import { toast } from 'sonner'
import type { FlowNodeType } from './palette'

// 定位工具：保存 / 试运行被配置错误的节点拦下时、以及点检查清单项时都要"选中它并移进视口"。
// 写法与原来编辑器里的 blockedByInvalidNode 一致，拆出来是为了编辑器主文件不超 300 行。

// 第一个配置有误的节点（configError 由节点表单校验写回）
export function firstInvalidNode(nodes: FlowNodeType[]): FlowNodeType | undefined {
  return nodes.find((n) => n.data.configError)
}

// 提示配置有误的节点并定位到它（AC-034 ③）。返回 true 表示"有节点配置有误，调用方应拦下"。
// 已选中的不重选：重选会清掉当前的标红。
export function reportInvalidNode(
  nodes: FlowNodeType[],
  selectedId: string | undefined,
  select: (node: FlowNodeType) => void,
  fitTo: (nodeId: string) => void,
): boolean {
  const bad = firstInvalidNode(nodes)
  if (!bad) return false
  toast.error(`节点「${bad.data.label}${bad.data.detail ? ' · ' + bad.data.detail : ''}」配置有误：${bad.data.configError}`)
  if (bad.id !== selectedId) select(bad)
  fitTo(bad.id)
  return true
}
