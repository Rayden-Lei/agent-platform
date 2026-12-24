import type { ReactNode } from 'react'
import { confirm } from './confirm'

// 行内二次确认：替代 antd Popconfirm。点击后弹全局确认框（<ConfirmHost /> 挂在根部），
// 不再在按钮旁边挤一行「确认? 确定 取消」——那一行会把操作区的按钮挤变形。
interface Props {
  message: string
  onConfirm: () => void
  children: ReactNode
  confirmLabel?: string
  danger?: boolean
}

// 文案里第一个「？」之前当标题，之后当说明：
// 「确定删除该文档？删除后无法恢复」拆成标题 + 说明；没有问号的整段当标题。
function split(message: string): { title: string; content?: string } {
  const i = message.indexOf('？')
  if (i < 0) return { title: message }
  const rest = message.slice(i + 1).trim()
  return rest ? { title: message.slice(0, i + 1), content: rest } : { title: message }
}

export default function InlineConfirm({ message, onConfirm, children, confirmLabel = '确认', danger = false }: Props) {
  const ask = () => {
    const { title, content } = split(message)
    // 动作本身就叫"取消××"时，另一个按钮不能也叫"取消"：两个取消挨在一起，分不清哪个是反悔
    const cancelText = confirmLabel.startsWith('取消') ? '返回' : undefined
    void confirm({ title, content, okText: confirmLabel, cancelText, danger }).then((ok) => { if (ok) onConfirm() })
  }
  return (
    <span onClick={(e) => { e.stopPropagation(); ask() }} role="button" tabIndex={0} onKeyDown={(e) => { if (e.key === 'Enter') ask() }}>
      {children}
    </span>
  )
}
