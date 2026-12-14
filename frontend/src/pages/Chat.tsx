import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { toast } from 'sonner'
import { getConversation } from '../api'
import { useAuth } from '../store/auth'
import { visibleNavItems } from '../constants/nav'
import { useQueryState } from '../hooks/useQueryState'
import { errorText } from '../utils/errors'
import { conversationPath } from '../components/chat/conversationPath'
import ChatModelPage from './chat/ChatModelPage'
import CallerAgentPicker from './chat/CallerAgentPicker'

// 对话入口：/chat 是模型对话页（调用者没有模型权限，落在"选智能体"页）。
// 同时兼容拆分前的旧地址：?kind=agent|workflow&target=、以及只带 ?conversation= 的会话深链
// （运行详情、审计日志、工作台都还按老格式指向这里），解析归属后重定向到独立页面，不带兼容分支。
const LEGACY_DEFAULTS: { kind?: string; target?: string; conversation?: string; model?: string } = {
  kind: undefined, target: undefined, conversation: undefined, model: undefined,
}

export default function Chat() {
  const navigate = useNavigate()
  const role = useAuth((s) => s.user?.role)
  // 模型菜单只在 admin / developer 的导航里；调用者进 /chat 时看到的是可用智能体选择页
  const canViewModels = visibleNavItems(role).some((item) => item.key === '/models')
  const [query] = useQueryState(LEGACY_DEFAULTS)
  const [resolving, setResolving] = useState(false)

  const { kind, target, conversation, model } = query
  // 带 model 的 conversation 地址是模型对话页的正常形态，不再进解析分支（否则会自己跳自己）
  const needsRedirect = !!kind || !!target || (!!conversation && !model)

  useEffect(() => {
    if (!needsRedirect) return
    const cid = conversation ? Number(conversation) : undefined
    // 旧链接可能只带 target 不带 kind（智能体详情此前的形态），按智能体处理
    const targetKind = kind ?? 'agent'
    const targetId = target ? Number(target) : undefined
    if (target && !Number.isFinite(targetId)) {
      navigate('/chat', { replace: true })
      return
    }
    if (targetId && targetKind === 'agent') {
      navigate(`/agents/${targetId}/chat${cid ? `?conversation=${cid}` : ''}`, { replace: true })
      return
    }
    if (targetId && targetKind === 'workflow') {
      navigate(`/workflows/${targetId}/run`, { replace: true })
      return
    }
    if (targetId && targetKind === 'model') {
      navigate(`/chat?model=${targetId}${cid ? `&conversation=${cid}` : ''}`, { replace: true })
      return
    }
    if (!cid) return
    // 只带会话：按会话自己的 kind / target 决定去哪个页面。拿第一个对象顶替会让续聊落到别人的会话上（后端 404）。
    setResolving(true)
    getConversation(cid)
      .then((conv) => navigate(conversationPath(conv) ?? '/chat', { replace: true }))
      .catch((e) => {
        toast.error(errorText(e, '会话不存在或已删除'))
        navigate('/chat', { replace: true })
      })
  }, [needsRedirect, kind, target, conversation, navigate])

  if (needsRedirect) {
    return (
      <div className="flex flex-1 items-center justify-center text-[13px]" style={{ color: 'var(--fg-muted)' }}>
        {resolving ? '正在打开会话…' : '正在跳转…'}
      </div>
    )
  }

  return canViewModels ? <ChatModelPage /> : <CallerAgentPicker />
}
