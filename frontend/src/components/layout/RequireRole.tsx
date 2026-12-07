import type { ReactNode } from 'react'
import { useLocation } from 'react-router-dom'
import { requiredRoles } from '../../constants/nav'
import { useAuth } from '../../store/auth'
import Forbidden from '../../pages/Forbidden'

// 路由级角色守卫（docs/15 OP-19）：角色要求只从 NAV_ITEMS 推导，与侧栏菜单同源。
// 放在 AppLayout 的内容区：无权时原地渲染无权限页，URL 不变，页面组件根本不挂载、不会发出该页的请求。
export default function RequireRole({ children }: { children: ReactNode }) {
  const { pathname } = useLocation()
  const role = useAuth((s) => s.user?.role)
  const allowed = requiredRoles(pathname)
  // 不受限的页面（工作台、对话、个人中心）不等角色，照常渲染
  if (!allowed) return children
  // 受限页面在角色还没就绪（刷新瞬间、用户信息尚未同步）时先不判，免得闪一下无权限页；useSessionSync 会补上角色
  if (!role) return null
  if (!allowed.includes(role)) return <Forbidden />
  return children
}
