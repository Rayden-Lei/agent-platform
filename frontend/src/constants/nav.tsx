import type { ReactNode } from 'react'
import { MessageSquare, ScrollText, Clock, LayoutDashboard, Database, FileText, History, KeyRound, Network, Bot, Settings, Users, Zap, Wrench, BookOpen, Blocks, Binary, Cpu, MessagesSquare } from 'lucide-react'

// 导航表：菜单项、分组、角色可见性与页面标题的唯一来源（docs/01 第 3 节权限矩阵、docs/17 §2 分组）。
// 详情页（/agents/3）按路径前缀匹配到父菜单，标题显示父菜单名。
// 分组只影响呈现、不影响权限；空组不渲染（caller 只有两组，不能留下空标题）。
export type NavGroup = 'overview' | 'build' | 'capability' | 'chat' | 'operation' | 'system'

// 组的显示顺序与标题；没有成员的组会被 visibleNavGroups 丢掉
export const NAV_GROUPS: { key: NavGroup; label: string }[] = [
  { key: 'overview', label: '概览' },
  { key: 'chat', label: '对话' },
  { key: 'build', label: '构建' },
  { key: 'capability', label: '能力' },
  { key: 'operation', label: '运营' },
  { key: 'system', label: '系统' },
]

export interface NavItem {
  key: string
  label: string
  icon: ReactNode
  group: NavGroup
  roles?: string[] // 缺省 = 所有登录角色可见
}

export const NAV_ITEMS: NavItem[] = [
  { key: '/', label: '工作台', icon: <LayoutDashboard />, group: 'overview' },
  { key: '/chat', label: '对话', icon: <MessageSquare />, group: 'chat' },
  { key: '/agents', label: '智能体', icon: <Bot />, group: 'build', roles: ['admin', 'developer'] },
  { key: '/prompt-templates', label: '提示词模板', icon: <FileText />, group: 'build', roles: ['admin', 'developer'] },
  { key: '/knowledge-bases', label: '知识库', icon: <Database />, group: 'build', roles: ['admin', 'developer'] },
  { key: '/workflows', label: '工作流', icon: <Network />, group: 'build', roles: ['admin', 'developer'] },
  { key: '/models', label: '模型', icon: <Zap />, group: 'capability', roles: ['admin', 'developer'] },
  // 向量模型与对话模型分开：协议（embeddings vs chat/completions）与字段都不同，混在一页会让人选错
  { key: '/embedding-models', label: '向量模型', icon: <Binary />, group: 'capability', roles: ['admin', 'developer'] },
  { key: '/tools', label: '工具', icon: <Wrench />, group: 'capability', roles: ['admin', 'developer'] },
  { key: '/skills', label: '技能', icon: <BookOpen />, group: 'capability', roles: ['admin', 'developer'] },
  { key: '/mcp-servers', label: 'MCP 连接器', icon: <Blocks />, group: 'capability', roles: ['admin', 'developer'] },
  // 对话日志看"用户问了什么、答得怎么样"（全部渠道的会话），与 /chat 里"我自己的会话"不是一回事
  { key: '/conversation-logs', label: '对话日志', icon: <MessagesSquare />, group: 'operation', roles: ['admin', 'developer'] },
  { key: '/runs', label: '运行记录', icon: <History />, group: 'operation', roles: ['admin', 'developer'] },
  // 调用日志与运行记录并列：运行记录是"业务上发生了什么"，调用日志是"上游到底收到了什么"，排查时两张表要对着看
  { key: '/llm-logs', label: '模型调用日志', icon: <Cpu />, group: 'operation', roles: ['admin', 'developer'] },
  { key: '/schedules', label: '定时任务', icon: <Clock />, group: 'operation', roles: ['admin', 'developer'] },
  { key: '/api-keys', label: 'API Key', icon: <KeyRound />, group: 'operation', roles: ['admin', 'developer'] },
  { key: '/users', label: '用户管理', icon: <Users />, group: 'system', roles: ['admin'] },
  { key: '/audit-logs', label: '审计日志', icon: <ScrollText />, group: 'system', roles: ['admin'] },
  { key: '/system-settings', label: '系统参数', icon: <Settings />, group: 'system', roles: ['admin', 'developer'] },
]

export const visibleNavItems = (role?: string | null) => NAV_ITEMS.filter((item) => !item.roles || (role && item.roles.includes(role)))

// 侧栏用：按 NAV_GROUPS 的顺序分组，丢掉没有可见成员的组（组标题都在、项都在空组时会是空标题）
export function visibleNavGroups(role?: string | null): { key: NavGroup; label: string; items: NavItem[] }[] {
  const visible = visibleNavItems(role)
  return NAV_GROUPS.map((g) => ({ ...g, items: visible.filter((item) => item.group === g.key) })).filter((g) => g.items.length > 0)
}

// 手机导航（2026-12-14 起）：抽屉首屏只承担这两组 —— 概览（工作台）放抽屉底栏，对话由"新对话 + 最近对话"承担；
// 其余组（构建 / 能力 / 运营 / 系统）收进 /manage 管理页。抽屉与管理页都从这里取，口径只有一处
export const MOBILE_HOME_GROUPS: NavGroup[] = ['overview', 'chat']
export const manageNavGroups = (role?: string | null) => visibleNavGroups(role).filter((g) => !MOBILE_HOME_GROUPS.includes(g.key))

// 手机顶栏左侧的返回：/manage 和它下面的后台列表页（/models、/tools…）显示「‹」代替「☰」，
// 返回值是"没有站内历史可退"（直接打开链接）时的落点；其余页面返回 null，仍显示「☰」。
// 详情页与编辑器自带页内「返回」按钮（DetailPage / EditorHeader），这里不重复给。
export function mobileBackFallback(pathname: string): string | null {
  if (pathname === '/manage') return '/'
  const item = NAV_ITEMS.find((i) => i.key === pathname)
  return item && !MOBILE_HOME_GROUPS.includes(item.group) ? '/manage' : null
}

// 不在菜单里的页面（从顶栏 / 手机抽屉进入）单独给标题，侧栏也不高亮任何一项——否则会落到"工作台"
const EXTRA_TITLES: Record<string, string> = { '/profile': '个人中心', '/manage': '管理' }

// 路径第一段对应的菜单项（/agents/3/edit → /agents 项）；不在菜单里返回 undefined
export function navItemFor(pathname: string): NavItem | undefined {
  const first = pathname.split('/').filter(Boolean)[0]
  if (!first) return undefined
  return NAV_ITEMS.find((i) => i.key === `/${first}`)
}

// 路由级角色要求：唯一来源是 NAV_ITEMS，路由守卫与侧栏菜单同源，不再在 App.tsx 手写一份"哪个路由给谁"。
// 返回 null 表示所有登录角色可进：菜单项没写 roles（/、/chat），或路径不在菜单里（/profile、未知路径）。
export function requiredRoles(pathname: string): string[] | null {
  // 智能体对话页是使用入口而不是管理页：caller 也能和已发布的智能体对话（是否可用由服务端校验），
  // 不能沿用 /agents 管理页的 admin / developer 限制，否则拆分后调用者失去了唯一的对话能力
  if (/^\/agents\/\d+\/chat\/?$/.test(pathname)) return null
  return navItemFor(pathname)?.roles ?? null
}

// 当前路径对应的菜单 key：最长前缀匹配（/agents/3 → /agents；/ 只匹配自身）；不在菜单里的页面返回空串
export function activeNavKey(pathname: string): string {
  if (pathname === '/') return '/'
  if (EXTRA_TITLES[pathname]) return ''
  const match = NAV_ITEMS.filter((i) => i.key !== '/' && (pathname === i.key || pathname.startsWith(i.key + '/'))).sort((a, b) => b.key.length - a.key.length)[0]
  return match?.key ?? '/'
}

// 顶栏的位置提示："构建 / 智能体"。只有一项的组（工作台、对话）与页面同名，不重复写组名
export function navTrail(pathname: string): string[] {
  const item = NAV_ITEMS.find((i) => i.key === activeNavKey(pathname))
  if (!item) return [navTitle(pathname)]
  const group = NAV_GROUPS.find((g) => g.key === item.group)
  return group && NAV_ITEMS.filter((i) => i.group === group.key).length > 1 ? [group.label, item.label] : [item.label]
}

export const navTitle = (pathname: string) => EXTRA_TITLES[pathname] ?? NAV_ITEMS.find((i) => i.key === activeNavKey(pathname))?.label ?? '工作台'
