import type { ReactNode } from 'react'

// 三个对话页面共用的工作台外壳（参考 Codex 的克制版式）：
// 桌面端是一张圆角大卡片，左栏浅底分隔、右栏纯白；移动端只保留当前一栏，靠 showList 切换。
// 只负责布局，不含取数与业务 —— 三个页面各自决定左栏里放什么（会话列表 / 运行历史）。
interface Props {
  sidebar: ReactNode
  children: ReactNode
  isMobile: boolean
  showList: boolean
}

export default function ChatWorkspace({ sidebar, children, isMobile, showList }: Props) {
  if (isMobile) {
    // 移动端是整屏单栏：对话区给白底，会话列表给浅底，跟桌面端的分栏层次一致
    return (
      <div
        className="chat-mobile-shell flex min-h-0 flex-1 flex-col overflow-hidden"
        style={{ background: showList ? 'var(--bg-soft-2)' : 'var(--bg-elev)' }}
      >
        {showList ? sidebar : children}
      </div>
    )
  }
  return (
    <div className="flex min-h-0 flex-1">
      <div
        className="flex min-h-0 min-w-0 flex-1 overflow-hidden rounded-[18px]"
        style={{ background: 'var(--bg-elev)', border: '1px solid var(--border)', boxShadow: 'var(--shadow)' }}
      >
        <aside
          className="flex min-h-0 shrink-0 flex-col"
          style={{ width: 292, background: 'var(--bg-soft-2)', borderRight: '1px solid var(--border)' }}
        >
          {sidebar}
        </aside>
        <section className="flex min-h-0 min-w-0 flex-1 flex-col">{children}</section>
      </div>
    </div>
  )
}

// 左栏容器：内边距与滚动都交给它，页面只往里塞对象区 + 会话列表 / 运行历史
export function ChatSidebarBody({ children, isMobile }: { children: ReactNode; isMobile: boolean }) {
  return (
    <div
      className="flex h-full min-h-0 flex-col gap-2.5"
      style={{ padding: isMobile ? '10px 12px' : '12px 12px 10px' }}
    >
      {children}
    </div>
  )
}
