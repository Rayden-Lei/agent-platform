import { ShieldAlert } from 'lucide-react'
import { useLocation, useNavigate } from 'react-router-dom'
import { navItemFor } from '../constants/nav'
import { roleLabel } from '../constants/status'
import { useAuth } from '../store/auth'
import Button from '../components/ui/Button'

// 无权限页（docs/15 OP-19）：在地址栏直接输入管理页地址时原地说明原因，而不是白屏加一串接口 403。
// 排版与 EmptyState / ErrorState 一致：图标 → 标题 → 说明 → 主按钮；URL 不变，用户能看出自己访问的是哪个地址。
export default function Forbidden() {
  const { pathname } = useLocation()
  const navigate = useNavigate()
  const role = useAuth((s) => s.user?.role)
  const page = navItemFor(pathname)?.label ?? '此页面'
  const roleName = roleLabel[role] || role || '当前账号'

  return (
    <div className="flex flex-1 flex-col items-center justify-center gap-3 py-16">
      <ShieldAlert className="size-8 text-muted-foreground/60" aria-hidden="true" />
      <div className="text-[15px] font-semibold">无权访问此页面</div>
      <div className="max-w-md text-center text-[13px] leading-relaxed text-muted-foreground">
        当前账号（{roleName}）没有权限访问「{page}」。如需访问，请联系管理员。
      </div>
      <Button variant="primary" size="md" onClick={() => navigate('/')}>返回工作台</Button>
    </div>
  )
}
