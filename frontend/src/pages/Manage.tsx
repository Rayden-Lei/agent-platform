import { ChevronRight } from 'lucide-react'
import { manageNavGroups } from '../constants/nav'
import { useAuth } from '../store/auth'
import { useGuardedNavigate } from '../hooks/useGuardedNavigate'
import EmptyState from '../components/common/EmptyState'

// 管理页 /manage（2026-12-14 起，手机导航抽屉底栏的「管理」进入）：构建 / 能力 / 运营 / 系统四组后台入口的分组列表。
// 手机抽屉只放对话（新对话 + 最近对话），后台菜单整页列在这里，按手机设置页的样式分组成卡片，每行 48px 好点按。
// 菜单项与可见性只来自 constants/nav.tsx（与桌面侧栏同源），新增菜单不用改这一页。
// 桌面侧栏已经常驻全部菜单，所以侧栏里没有这一项；桌面直接打开这个地址也能正常用。
export default function Manage() {
  const role = useAuth((s) => s.user?.role)
  const go = useGuardedNavigate()
  const groups = manageNavGroups(role)

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-y-auto overscroll-contain">
      {groups.length === 0 ? (
        // 调用者角色没有后台菜单；抽屉里不会出现入口，这里兜住直接输地址进来的情况
        <EmptyState description="当前账号没有可管理的功能。" action={{ label: '去对话', onClick: () => go('/chat') }} />
      ) : (
        <div className="mx-auto flex w-full max-w-[640px] flex-col gap-5 pb-4">
          {groups.map((group) => (
            <section key={group.key} aria-labelledby={`manage-${group.key}`}>
              <h2
                id={`manage-${group.key}`}
                className="m-0 mb-1.5 px-1 text-[12.5px] font-medium tracking-wide"
                style={{ color: 'var(--fg-subtle)' }}
              >
                {group.label}
              </h2>
              <div className="overflow-hidden rounded-xl border border-border bg-card">
                {group.items.map((item, i) => (
                  <button
                    key={item.key}
                    type="button"
                    onClick={() => go(item.key)}
                    className="relative flex min-h-12 w-full items-center gap-3 px-3.5 text-left outline-none transition-colors hover:bg-accent active:bg-accent focus-visible:bg-accent"
                  >
                    {/* 行间分隔线从文字左缘开始（14 内边距 + 30 图标 + 12 间距 = 56px），整条贯穿会把一组切成一格一格的表格 */}
                    {i > 0 && (
                      <span aria-hidden="true" className="pointer-events-none absolute left-14 right-0 top-0 h-px" style={{ background: 'var(--border)' }} />
                    )}
                    <span
                      className="flex size-[30px] shrink-0 items-center justify-center rounded-lg [&>svg]:size-4"
                      style={{ background: 'color-mix(in srgb, var(--accent) 10%, transparent)', color: 'var(--accent)' }}
                      aria-hidden="true"
                    >
                      {item.icon}
                    </span>
                    <span className="min-w-0 flex-1 truncate text-[15px]" style={{ color: 'var(--fg)' }}>{item.label}</span>
                    <ChevronRight className="size-4 shrink-0" style={{ color: 'var(--fg-subtle)' }} aria-hidden="true" />
                  </button>
                ))}
              </div>
            </section>
          ))}
        </div>
      )}
    </div>
  )
}
