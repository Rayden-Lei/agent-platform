import { Fragment, Suspense, useEffect, useState } from 'react'
import { toast } from 'sonner'
import { ChevronDown, ChevronLeft, LogOut, Menu, User } from 'lucide-react'
import { Outlet, useNavigate, useLocation } from 'react-router-dom'
import { Sheet, SheetContent, SheetTitle } from '@/components/shadcn/sheet'
import { Skeleton } from '@/components/shadcn/skeleton'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from '@/components/shadcn/dropdown-menu'
import { useAuth } from '../store/auth'
import { useUnsaved } from '../store/unsaved'
import { useTheme } from '../store/theme'
import { mobileBackFallback, navTitle, navTrail } from '../constants/nav'
import { roleLabel } from '../constants/status'
import SideNav from './layout/SideNav'
import MobileNav from './layout/MobileNav'
import RequireRole from './layout/RequireRole'
import DegradedBanner from './layout/DegradedBanner'
import AlertBell from './layout/AlertBell'
import ForcePasswordModal from './layout/ForcePasswordModal'
import AppearanceMenu from './theme/AppearanceMenu'
import Button from './ui/Button'
import GlassSurface from './theme/GlassSurface'
import { changeMyPassword } from '../api'
import { useSessionSync } from '../hooks/useSessionSync'

// 应用主框架：左侧玻璃导航 + 顶部玻璃栏 + 内容区。
// 页面背景铺一层光斑与点阵（styles/theme.css 的 .page-blobs / .page-dots），玻璃才有东西可糊。
// 移动端侧栏收进抽屉；断点用 CSS（lg）判断，不再依赖 antd Grid 的 JS 断点。
export default function AppLayout() {
  const navigate = useNavigate()
  const location = useLocation()
  const { user, logout, setAuth } = useAuth()
  const dirty = useUnsaved((s) => s.dirty)
  const glass = useTheme((s) => s.glass)
  const [drawerOpen, setDrawerOpen] = useState(false)
  const [isMobile, setIsMobile] = useState(() => typeof window !== 'undefined' && window.innerWidth < 1024)
  useSessionSync() // 进入应用与切回页面时刷新角色、菜单与"必须改密"（docs/15 OP-02）

  // 玻璃底色：关闭玻璃时退回实色，和 theme.css 的降级规则一致
  // 关闭玻璃时退回实色面板；开启时底色由 GlassSurface 内部的 .glass 提供，
  // 容器本身必须保持透明，否则玻璃采样到白板、折射失效。
  const solidBg = glass ? 'transparent' : 'var(--bg-elev)'
  // 手机顶栏左侧给返回还是菜单：非空即返回，值为没有站内历史时的落点
  const backFallback = mobileBackFallback(location.pathname)
  const trail = navTrail(location.pathname)

  // 视口宽度变化时切换移动端形态
  useEffect(() => {
    const onResize = () => setIsMobile(window.innerWidth < 1024)
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [])

  // 必须改密：改完旧令牌全部失效（token_version +1），先换上新令牌再整页重载，免得页面上还在跑的请求带着旧令牌 401 被踢回登录页
  const changePassword = async (oldPassword: string, newPassword: string) => {
    const r = await changeMyPassword({ old_password: oldPassword, new_password: newPassword })
    setAuth(r.token, r.user)
    toast.success('密码已修改')
    window.location.reload()
  }

  // 有未保存改动时拦刷新 / 关闭标签页（路由内跳转由 SideNav 拦）
  useEffect(() => {
    if (!dirty) return
    const handler = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = '' }
    window.addEventListener('beforeunload', handler)
    return () => window.removeEventListener('beforeunload', handler)
  }, [dirty])

  return (
    <div className="relative flex h-full overflow-hidden" style={{ background: 'var(--bg)' }}>
      {/* 背景光斑与点阵：纯装饰，不接收事件 */}
      <div className="page-blobs" aria-hidden="true" />
      <div className="page-dots" aria-hidden="true" />

      {/* 侧栏：桌面固定，移动端抽屉 */}
      {isMobile ? (
        <Sheet open={drawerOpen} onOpenChange={setDrawerOpen}>
          {/* 移动端抽屉是对话优先的 MobileNav（新对话 + 最近对话，管理菜单在第二屏），不再把桌面侧栏原样塞进来。
              宽度按手机屏走（最宽 300，窄屏右侧留一条遮罩可点关闭）；关闭按钮由 MobileNav 画在品牌区里，
              shadcn 自带的那个 16px 小叉在右上角离品牌区太远、也太小。
              对话框必须有标题供读屏使用（Radix 缺标题会在控制台报错），这里只给读屏、不显示；没有描述，显式关掉 aria-describedby */}
          <SheetContent
            side="left"
            showCloseButton={false}
            aria-describedby={undefined}
            className="w-[min(300px,84vw)] gap-0 p-0"
            style={{ background: 'var(--bg-elev)' }}
          >
            <SheetTitle className="sr-only">主导航</SheetTitle>
            <MobileNav onClose={() => setDrawerOpen(false)} />
          </SheetContent>
        </Sheet>
      ) : (
        <div
          className="relative h-full shrink-0"
          style={{ width: 212, background: solidBg, borderWidth: '0 1px 0 0', borderStyle: 'solid', borderColor: 'var(--border)' }}
        >
          <GlassSurface enabled={glass} />
          <div className="relative h-full overflow-y-auto">
            <SideNav />
          </div>
        </div>
      )}

      <div className="relative z-[1] flex min-w-0 flex-1 flex-col">
        {/* 顶栏 */}
        <header
          className="relative flex shrink-0 items-center"
          style={{ height: 52, background: solidBg, borderWidth: '0 0 1px 0', borderStyle: 'solid', borderColor: 'var(--border)' }}
        >
          <GlassSurface enabled={glass} />
          <div className="relative flex w-full items-center justify-between gap-3 px-4 sm:px-5">
          <div className="flex min-w-0 items-center gap-2">
            {/* 手机：管理页与后台列表页是二级页面，左侧给返回（有站内历史就后退，直接打开的链接退到上一级）；
                其余页面给菜单。按钮放到 36px，原来 28px 在手机上不好点 */}
            {isMobile && (backFallback ? (
              <Button
                variant="ghost" size="sm" className="size-9 px-0" aria-label="返回"
                onClick={() => (location.key !== 'default' ? navigate(-1) : navigate(backFallback))}
              >
                <ChevronLeft className="size-5" />
              </Button>
            ) : (
              <Button variant="ghost" size="sm" className="size-9 px-0" aria-label="打开菜单" onClick={() => setDrawerOpen(true)}>
                <Menu className="size-4" />
              </Button>
            ))}
            {/* 桌面页面自己有大标题，顶栏只给小字位置；手机页面标题常被收起，顶栏就是标题 */}
            {isMobile ? (
              <span className="truncate text-[15px] font-semibold text-foreground">{navTitle(location.pathname)}</span>
            ) : (
              <span className="flex items-center gap-1.5 truncate text-[13px] text-muted-foreground">
                {trail.map((label, i) => (
                  <Fragment key={label}>
                    {i > 0 && <span className="opacity-50" aria-hidden="true">/</span>}
                    <span className={i === trail.length - 1 ? 'text-foreground' : undefined}>{label}</span>
                  </Fragment>
                ))}
              </span>
            )}
          </div>

          <div className="flex shrink-0 items-center gap-1.5">
            {/* 站内通知只对 admin / developer（caller 调接口是 403，不渲染入口） */}
            {(user?.role === 'admin' || user?.role === 'developer') && <AlertBell />}
            <DegradedBanner />
            <AppearanceMenu />
            {/* 用户信息：头像取用户名首字母，点开是个人中心与退出登录（docs/15 OP-03） */}
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <button
                  type="button"
                  aria-label="账号菜单"
                  className="flex h-9 items-center gap-2 rounded-lg px-1.5 transition-colors hover:bg-accent"
                >
                  <span className="flex size-6 shrink-0 items-center justify-center rounded-full text-[11px] font-semibold" style={{ background: 'var(--accent)', color: 'var(--accent-fg)' }}>
                    {user?.username?.[0]?.toUpperCase()}
                  </span>
                  <span className="hidden text-[13px] sm:inline" style={{ color: 'var(--fg)' }}>{user?.username}</span>
                  <span className="hidden text-[12px] md:inline" style={{ color: 'var(--fg-subtle)' }}>
                    {roleLabel[user?.role] || user?.role}
                  </span>
                  <ChevronDown className="size-3.5 text-muted-foreground" />
                </button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end" className="w-40">
                <DropdownMenuItem onSelect={() => navigate('/profile')}>
                  <User className="size-3.5" />个人中心
                </DropdownMenuItem>
                <DropdownMenuSeparator />
                <DropdownMenuItem onSelect={() => { logout(); navigate('/login') }}>
                  <LogOut className="size-3.5" />退出登录
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </div>
          </div>
        </header>

        {/* 内容区：外层负责占位与内边距（min-height: 0 保证 flex 子项可收缩），页面自身滚动由各页面内部处理。
            内边距用类名不用行内样式：手机对话页要满屏，styles.css 里用 .app-main:has(.chat-mobile-shell) 把它清零，行内样式压不住 */}
        <main className={`app-main flex min-h-0 flex-1 flex-col overflow-hidden ${isMobile ? 'p-3' : 'p-5'}`}>
          <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
            {/* 路由级角色守卫（docs/15 OP-19）：角色不够时原地换成无权限页，页面组件不挂载、不发请求 */}
            <RequireRole>
              <Suspense fallback={<div className="flex flex-col gap-2 p-2"><Skeleton className="h-5 w-40" /><Skeleton className="h-32 w-full" /><Skeleton className="h-32 w-full" /></div>}>
                <Outlet />
              </Suspense>
            </RequireRole>
          </div>
        </main>
      </div>

      <ForcePasswordModal
        open={!!user?.must_change_password}
        username={user?.username}
        onSubmit={changePassword}
        onLogout={() => { logout(); navigate('/login') }}
      />
    </div>
  )
}
