import { useRef, useState } from 'react'
import Button from '../../components/ui/Button'
import Modal from '../../components/ui/Modal'
import type { FlowEdgeType, FlowNodeType } from './palette'

type Elements = { nodes: FlowNodeType[]; edges: FlowEdgeType[] }

// 删除确认：React Flow 默认按 Backspace 删除选中元素，误按即删且没有撤销（撤销在 3B 的 WF-20）。
// 按钮删除也走 deleteElements，同样先过这里；涉及节点才弹（连带删掉的连线一并列出），只删连线不弹，删了重连即可。
// confirmDelete 交给 ReactFlow 的 onBeforeDelete：返回的 Promise 在用户点删除 / 取消后才落定。
export function useDeleteConfirm() {
  const [pending, setPending] = useState<Elements | null>(null)
  const resolver = useRef<((ok: boolean) => void) | null>(null)

  const confirmDelete = ({ nodes, edges }: Elements) => {
    if (!nodes.length) return Promise.resolve(true)
    return new Promise<boolean>((resolve) => {
      resolver.current = resolve
      setPending({ nodes, edges })
    })
  }
  const settle = (ok: boolean) => {
    resolver.current?.(ok)
    resolver.current = null
    setPending(null)
  }
  return { pending, confirmDelete, settle }
}

export function DeleteNodesModal({ pending, onSettle }: { pending: Elements | null; onSettle: (ok: boolean) => void }) {
  return (
    <Modal
      open={!!pending}
      size="sm"
      title={`删除 ${pending?.nodes.length ?? 0} 个节点？`}
      onClose={() => onSettle(false)}
      footer={
        <>
          <Button variant="ghost" size="md" onClick={() => onSettle(false)}>取消</Button>
          <Button variant="danger" size="md" onClick={() => onSettle(true)}>删除</Button>
        </>
      }
    >
      <p className="m-0 text-[13px] text-muted-foreground">
        连同 {pending?.edges.length ?? 0} 条连线一起删除，删除后不能撤销。
      </p>
    </Modal>
  )
}
