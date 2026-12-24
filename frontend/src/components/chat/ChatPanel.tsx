import { useEffect, type ReactNode } from 'react'
import ChatInput from './ChatInput'
import MessageList from './MessageList'
import type { AttachmentDraft } from './useAttachmentDraft'
import type { ChatAttachment } from '../../api'
import { useFileDrop } from '../../hooks/useFileDrop'
import { useSpeech } from '../../hooks/useSpeech'
import { MINIMAL_CAPABILITIES, type ChatCapabilities, type FeedbackPayload, type Msg } from './types'

// 对话面板：头部插槽 + 消息流 + 输入条。登录对话页、装配页的调试面板、分享访客页共用（docs/15 FR-044）。
// 不发请求：消息与发送由调用方注入（页面取数 + useChatStream）；能看到哪些过程信息由 capabilities 决定，没传的项按"最少暴露"
interface Props {
  header?: ReactNode
  messages: Msg[]
  sending: boolean
  loading?: boolean
  emptyHint: ReactNode
  isMobile: boolean
  /** 登录对话页使用工作台版阅读面（无外框，容器由 ChatWorkspace 提供）；调试面板与分享页保持原有紧凑外观 */
  surface?: 'default' | 'workspace'
  /** 去掉外框与圆角：分享页嵌在别的网站里时，边框由宿主那一侧决定（docs/15 PB-08） */
  frameless?: boolean
  inputDisabled?: boolean
  inputPlaceholder?: string
  maxLength?: number
  capabilities?: Partial<ChatCapabilities>
  agentName?: string
  modelName?: string
  /** 输入坞工具行左侧的自定义控件（模型 / 思考强度），仅工作台版使用 */
  tools?: ReactNode
  /** 待发送的文件（docs/15 CH-13）；不传就没有上传入口。只有智能体开了文件上传的登录对话页会传 */
  attachments?: AttachmentDraft
  onSend: (text: string, attachments?: ChatAttachment[]) => void
  onStop: () => void
  onRegenerate: () => void
  /** 编辑已落库的问题后重答（docs/15 CH-06）；capabilities.allowEdit 为假时不生效 */
  onEdit?: (messageId: number, text: string) => void
  onShowDetails?: (msg: Msg) => void
  // 回答反馈（仅登录对话页传；分享页与调试面板不传，行为和现在完全一样）
  onFeedback?: (msg: Msg, payload: FeedbackPayload) => void
  onClearFeedback?: (msg: Msg) => void
  feedbackPendingIds?: ReadonlySet<number>
  /** 点了追问建议（docs/15 CH-16，仅智能体对话页传） */
  onPickSuggestion?: (question: string) => void
}

export default function ChatPanel({
  header, messages, sending, loading, emptyHint, isMobile, surface = 'default', frameless, inputDisabled, inputPlaceholder,
  maxLength, capabilities, agentName, modelName, tools, attachments, onSend, onStop, onRegenerate, onEdit, onShowDetails,
  onFeedback, onClearFeedback, feedbackPendingIds, onPickSuggestion,
}: Props) {
  const caps = { ...MINIMAL_CAPABILITIES, ...capabilities }
  const workspace = surface === 'workspace'
  const { stop: stopSpeaking } = useSpeech()
  // 切换会话（消息整批换掉）时停掉朗读：切到另一个会话还念着上一段的回答会让人以为读错了内容
  const speechHead = messages[0] ? `${messages[0].id ?? ''}:${messages[0].content.slice(0, 20)}` : ''
  useEffect(() => {
    stopSpeaking()
  }, [speechHead, stopSpeaking])
  // 离开页面（组件卸载、关标签页 / 切走被回收）时也停：不留一条看不见的朗读在后台继续读
  useEffect(() => {
    const onPageHide = () => stopSpeaking()
    window.addEventListener('pagehide', onPageHide)
    return () => {
      window.removeEventListener('pagehide', onPageHide)
      stopSpeaking()
    }
  }, [stopSpeaking])
  // 整个对话面板都能接住拖进来的文件：只认输入框那一小条，拖偏一点浏览器就会打开文件、把页面顶掉
  const drop = useFileDrop(inputDisabled ? undefined : attachments?.add)
  return (
    <div
      {...drop.handlers}
      className={`relative flex-1 flex flex-col min-w-0 min-h-0 overflow-hidden ${workspace ? 'chat-workspace-panel' : frameless ? '' : 'rounded-xl'}`}
      style={workspace ? undefined : {
        background: 'color-mix(in srgb, var(--bg) 60%, var(--bg-elev))',
        ...(frameless ? {} : { border: '1px solid var(--border-strong)', boxShadow: 'var(--shadow-card)' }),
      }}
    >
      {header && (
        <div
          className="shrink-0 flex items-center gap-2 px-4 sm:px-5"
          style={{
            height: workspace ? (isMobile ? 52 : 56) : undefined,
            paddingTop: workspace ? undefined : 10,
            paddingBottom: workspace ? undefined : 10,
            background: 'var(--bg-elev)',
            // 手机工作台不画分隔线：上面紧挨着全局顶栏的那一条，两条线相隔 50px 会把屏幕切成三段；
            // 消息区顶部有渐隐（styles.css 的 .chat-scroll-area），内容滚进头部时自然淡出
            borderBottom: workspace && isMobile ? 'none' : '1px solid var(--border)',
          }}
        >
          {header}
        </div>
      )}
      <MessageList
        messages={messages}
        sending={sending}
        isMobile={isMobile}
        loading={loading}
        emptyHint={emptyHint}
        capabilities={caps}
        agentName={agentName}
        plain={workspace}
        onShowDetails={onShowDetails}
        onRegenerate={caps.allowRegenerate ? onRegenerate : undefined}
        onEdit={caps.allowEdit ? onEdit : undefined}
        maxLength={maxLength}
        onFeedback={onFeedback}
        onClearFeedback={onClearFeedback}
        feedbackPendingIds={feedbackPendingIds}
        onPickSuggestion={onPickSuggestion}
      />
      <ChatInput
        disabled={inputDisabled}
        sending={sending}
        placeholder={inputPlaceholder}
        maxLength={maxLength}
        compact={isMobile}
        modelName={modelName}
        tools={tools}
        attachments={attachments}
        onSend={onSend}
        onStop={onStop}
      />
      {drop.active && (
        // 不接收指针事件：盖在上面的提示层如果能接事件，会让拖拽在它与下面的元素之间来回触发离开 / 进入
        <div className="pointer-events-none absolute inset-2 z-[3] flex items-center justify-center rounded-xl border-2 border-dashed border-primary bg-card/85">
          <span className="rounded-lg border border-border bg-card px-4 py-2 text-[14px] font-medium text-foreground">松开即可上传</span>
        </div>
      )}
    </div>
  )
}
