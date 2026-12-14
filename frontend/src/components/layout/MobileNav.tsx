import type { ReactNode } from 'react'
import { useLocation } from 'react-router-dom'
import { Bot, ChevronRight, LayoutDashboard, Settings2, SquarePen, X } from 'lucide-react'
import { activeNavKey, manageNavGroups } from '../../constants/nav'
import { useAuth } from '../../store/auth'
import { useGuardedNavigate } from '../../hooks/useGuardedNavigate'
import MobileNavRecent from './MobileNavRecent'

// 手机导航抽屉（2026-12-14 起，取代"把桌面侧栏原样塞进抽屉"）：对话优先。
// 手机上主要就是对话，桌面那份 6 组 18 项的后台菜单原样搬过来，要翻一屏多才找得到"对话"。
// - 抽屉里：新对话 + 搜索对话 + 最近对话；底栏是"工作台"和"管理"。
//   手机上这里是找会话的唯一入口：对话页头部原来的"会话"按钮与它重复，已去掉。
// - "管理"进入独立的 /manage 页（pages/Manage），构建 / 能力 / 运营 / 系统四组在那里整页列出 ——
//   不在抽屉里再套一层二级菜单，抽屉只管对话。
// 只有调用者角色时没有后台菜单，底栏只剩"工作台"。

// 当前项 / 主操作的主题色浅底（与对话页用户气泡同一种做法，8 套主题和深色下都成立）
const ACCENT_TINT = 'color-mix(in srgb, var(--accent) 10%, transparent)'
const ROW_CLASS = 'outline-none transition-colors active:bg-accent focus-visible:ring-[3px] focus-visible:ring-ring/50'

interface Props { onClose: () => void }

export default function MobileNav({ onClose }: Props) {
  const location = useLocation()
  const role = useAuth((s) => s.user?.role)
  const guardedNavigate = useGuardedNavigate()
  const current = activeNavKey(location.pathname)
  const manageGroups = manageNavGroups(role)
  // 在管理页本身，或在任一后台页面里时，"管理"都算当前所在的区域
  const inManage = location.pathname === '/manage' || manageGroups.some((g) => g.items.some((i) => i.key === current))
  // 有未保存改动时先确认；确认离开才关抽屉，取消则抽屉留着
  const go = (to: string) => guardedNavigate(to, onClose)

  // 新对话：在智能体 / 模型对话页里就留在同一个对象上开一段新的，其余页面回到 /chat
  const newChatPath = () => {
    const agentChat = location.pathname.match(/^\/agents\/(\d+)\/chat\/?$/)
    if (agentChat) return `/agents/${agentChat[1]}/chat`
    const model = location.pathname === '/chat' ? new URLSearchParams(location.search).get('model') : null
    return model ? `/chat?model=${encodeURIComponent(model)}` : '/chat'
  }

  return (
    // 抽屉铺满整个视口高度（viewport-fit=cover），上下左三边让出安全区，否则品牌区会钻到刘海下面
    <div
      className="flex h-full flex-col"
      style={{ paddingTop: 'env(safe-area-inset-top)', paddingBottom: 'env(safe-area-inset-bottom)', paddingLeft: 'env(safe-area-inset-left)' }}
    >
      <div className="flex shrink-0 items-center gap-2.5 py-3 pl-4 pr-2">
        <span
          className="flex size-8 shrink-0 items-center justify-center rounded-[9px] [&>svg]:size-[18px]"
          style={{ background: 'var(--accent)', color: 'var(--accent-fg)' }}
          aria-hidden="true"
        >
          <Bot />
        </span>
        <span className="min-w-0 flex-1 truncate text-[15px] font-semibold" style={{ color: 'var(--fg)' }}>
          智枢<span style={{ color: 'var(--fg-subtle)' }}>·</span>智能体平台
        </span>
        <button
          type="button"
          onClick={onClose}
          aria-label="关闭菜单"
          className={`flex size-10 shrink-0 items-center justify-center rounded-full ${ROW_CLASS}`}
          style={{ color: 'var(--fg-muted)' }}
        >
          <X className="size-[18px]" aria-hidden="true" />
        </button>
      </div>

      <div className="shrink-0 px-3 pb-1">
        <button
          type="button"
          onClick={() => go(newChatPath())}
          className={`flex h-11 w-full items-center gap-2.5 rounded-xl px-3.5 text-[15px] font-medium ${ROW_CLASS}`}
          style={{ background: ACCENT_TINT, color: 'var(--accent)' }}
        >
          <SquarePen className="size-[18px]" aria-hidden="true" />
          新对话
        </button>
      </div>
      {/* 会话区：搜索框 + 最近对话，自己负责只让列表滚动 */}
      <MobileNavRecent onOpen={go} />

      <div className="flex shrink-0 gap-1 px-3 py-2" style={{ borderTop: '1px solid var(--border)' }}>
        <FooterButton icon={<LayoutDashboard />} label="工作台" active={current === '/'} isPage={current === '/'} onClick={() => go('/')} />
        {manageGroups.length > 0 && (
          <FooterButton
            icon={<Settings2 />}
            label="管理"
            trailing={<ChevronRight />}
            active={inManage}
            isPage={location.pathname === '/manage'}
            onClick={() => go('/manage')}
          />
        )}
      </div>
    </div>
  )
}

// 底栏按钮：active 是视觉高亮（所在区域），isPage 才是读屏的"当前页"——在 /models 这类后台页时"管理"高亮，但它不是当前页
function FooterButton({ icon, label, trailing, active, isPage, onClick }: {
  icon: ReactNode
  label: string
  trailing?: ReactNode
  active: boolean
  isPage: boolean
  onClick: () => void
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-current={isPage ? 'page' : undefined}
      className={`flex h-11 min-w-0 flex-1 items-center gap-2.5 rounded-xl px-3 text-[15px] [&_svg]:size-[18px] [&_svg]:shrink-0 ${ROW_CLASS}`}
      // 非高亮时不写底色：留给 active:bg-accent 做按下反馈（行内样式会压住它）
      style={{ background: active ? ACCENT_TINT : undefined, color: active ? 'var(--accent)' : 'var(--fg-muted)', fontWeight: active ? 600 : 400 }}
    >
      {icon}
      <span className="min-w-0 flex-1 truncate text-left">{label}</span>
      {trailing && <span className="flex opacity-60">{trailing}</span>}
    </button>
  )
}
