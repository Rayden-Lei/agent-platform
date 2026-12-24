import type { ReactNode } from 'react'
import { confirmAction } from './confirm'

// 行内二次确认：替代 antd Popconfirm。点击后弹全局确认框（<ConfirmHost /> 挂在根部），
// 不再在按钮旁边挤一行「确认? 确定 取消」——那一行会把操作区的按钮挤变形。
interface Props {
  message: string
  onConfirm: () => void
  children: ReactNode
  confirmLabel?: string
  danger?: boolean
}

export default function InlineConfirm({ message, onConfirm, children, confirmLabel = '确认', danger = false }: Props) {
  const ask = () => { void confirmAction(message, { label: confirmLabel, danger }).then((ok) => { if (ok) onConfirm() }) }
  return (
    <span onClick={(e) => { e.stopPropagation(); ask() }} role="button" tabIndex={0} onKeyDown={(e) => { if (e.key === 'Enter') ask() }}>
      {children}
    </span>
  )
}
