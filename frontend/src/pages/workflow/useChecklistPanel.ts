import { useMemo, useState } from 'react'
import { toast } from 'sonner'
import { confirm } from '../../components/ui/confirm'
import { useChecklist } from './useChecklist'
import { toGraph, type FlowEdgeType, type FlowNodeType } from './palette'

// 编辑器的"检查清单"接线（docs/15 WF-03）：校验、面板开关、点项定位、发布前拦截、409 冲突后的重载。
// 单独一个文件是为了 WorkflowEditor 只保留画布编排（主文件超 300 行的约束）。
interface Args {
  nodes: FlowNodeType[]
  edges: FlowEdgeType[]
  selectNode: (node: FlowNodeType) => void
  fitTo: (nodeId: string) => void
  /** 重新拉取草稿（放弃本地修改） */
  reload: () => void
}

export function useChecklistPanel({ nodes, edges, selectNode, fitTo, reload }: Args) {
  const [open, setOpen] = useState(false)
  const graph = useMemo(() => toGraph(nodes, edges), [nodes, edges])
  const checklist = useChecklist(graph)

  // 点清单里的某一项：选中对应节点并移到视口里（没有 node_id 的项不可点）
  const locateNode = (nodeId: string) => {
    const node = nodes.find((n) => n.id === nodeId)
    if (!node) return
    selectNode(node)
    fitTo(nodeId)
  }

  // 打开面板：先重新校验一次，别拿 800ms 前的旧结果给人看
  const openPanel = () => {
    checklist.refresh()
    setOpen(true)
  }

  // 发布前有 error 时先打开清单而不是直接发请求（清单能逐条定位到出问题的节点）。
  // 发布是"此刻"的动作，不能拿防抖窗口前的旧结果来判断 —— 先同步校验一次。
  const openPublish = async () => {
    const fresh = await checklist.validateNow()
    if (fresh.errors.length > 0) {
      setOpen(true)
      toast.error(`图有 ${fresh.errors.length} 处问题，先按检查清单改完再发布`)
      return false
    }
    return true
  }

  // 保存遇到 409（被别人改过）：提示后让用户决定要不要放弃本地修改重新拉取
  const onConflict = async () => {
    const ok = await confirm({
      title: '已被他人修改',
      content: '这个工作流在你编辑期间被别人保存过。继续保存会覆盖对方的改动。重新加载会放弃你本地的修改。',
      okText: '重新加载',
      cancelText: '继续编辑',
      danger: true,
    })
    if (ok) reload()
  }

  return { checklist, open, setOpen, openPanel, locateNode, openPublish, onConflict }
}