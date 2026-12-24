import { Bot } from 'lucide-react'
import { useLocation } from 'react-router-dom'
import { activeNavKey, visibleNavGroups } from '../../constants/nav'
import { useAuth } from '../../store/auth'
import { useGuardedNavigate } from '../../hooks/useGuardedNavigate'

// 侧边导航：菜单按角色过滤后分组（docs/17 §2 分组表），详情页高亮父菜单；有未保存改动时先确认再跳转。
// 视觉走新的浅色玻璃侧栏，导航项自绘（不在任何 UI 库里找 Menu）。
// 行高 30px、组间距 10px：admin 全部 19 项在 820px 高的窗口里一屏放得下，不用滚侧栏。
interface Props { onNavigate?: () => void }

export default function SideNav({ onNavigate }: Props) {
  const location = useLocation()
  const role = useAuth((s) => s.user?.role)
  const guardedNavigate = useGuardedNavigate()
  const current = activeNavKey(location.pathname)
  const go = (key: string) => guardedNavigate(key, onNavigate)
  const groups = visibleNavGroups(role)

  return (
    <div className="h-full flex flex-col" style={{ padding: '14px 10px' }}>
      {/* 品牌区 */}
      <div className="flex items-center gap-2 px-2 pb-3">
        <div
          className="w-[26px] h-[26px] rounded-[7px] flex items-center justify-center shrink-0 text-[13px]"
          style={{ background: 'var(--accent)', color: 'var(--accent-fg)' }}
        >
          <Bot />
        </div>
        <div className="text-[13.5px] font-semibold leading-tight" style={{ color: 'var(--fg)' }}>
          智枢<span style={{ color: 'var(--fg-subtle)' }}>·</span>智能体平台
        </div>
      </div>

      <nav className="flex-1 overflow-y-auto flex flex-col gap-px" aria-label="主导航">
        {groups.map((group, gi) => (
          <div key={group.key} className="flex flex-col gap-px">
            {/* 组标题只做视觉分隔。只有一项的组（工作台、对话）不写标题：标题和唯一的菜单项同名，重复一遍还占一行 */}
            {group.items.length > 1 && (
              <div
                className="px-2.5 text-[11px] font-medium leading-4"
                style={{ color: 'var(--fg-subtle)', marginTop: gi === 0 ? 0 : 10, marginBottom: 2 }}
              >
                {group.label}
              </div>
            )}
            {group.items.map((item) => {
              const active = item.key === current
              return (
                <button
                  key={item.key}
                  type="button"
                  onClick={() => go(item.key)}
                  aria-current={active ? 'page' : undefined}
                  className={`flex h-[30px] shrink-0 items-center gap-2.5 rounded-lg px-2.5 text-left text-[13px] transition-colors ${active ? 'bg-accent font-medium text-primary' : 'text-muted-foreground hover:bg-accent/60 hover:text-foreground'}`}
                >
                  <span className={`flex shrink-0 items-center [&>svg]:size-[15px] ${active ? '' : 'opacity-75'}`}>{item.icon}</span>
                  <span className="truncate">{item.label}</span>
                </button>
              )
            })}
          </div>
        ))}
      </nav>
    </div>
  )
}
