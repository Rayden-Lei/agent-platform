import type { ReactNode } from 'react'
import { ThumbsDown, ThumbsUp } from 'lucide-react'
import { Skeleton } from '@/components/shadcn/skeleton'
import type { ConversationLogRow, MessageFeedback, MessageRow } from '../../api'
import { FEEDBACK_REASON_LABELS } from '../../constants/feedback'
import { useIsMobile } from '../../hooks/useIsMobile'
import { formatDateTime } from '../../utils/time'
import AssistantMessage from '../chat/AssistantMessage'
import UserMessage from '../chat/UserMessage'
import { toChatMessages } from '../chat/messages'
import { FULL_CAPABILITIES, type ChatCapabilities } from '../chat/types'
import EmptyState from '../common/EmptyState'
import ErrorBoundary from '../common/ErrorBoundary'
import ErrorState from '../common/ErrorState'
import StatusTag from '../common/StatusTag'
import Drawer from '../ui/Drawer'

// 对话日志详情：只读回放一个会话。消息渲染复用对话页的组件，看到的与使用者当时看到的一致；
// 没有用 MessageList —— 它为实时对话设计（吸附底部、流式占位），审阅要从头往下读，还要标出被替换的消息。
interface Props {
  open: boolean
  conversationId: number | null
  /** 从列表点开时有会话信息；从运行记录 / 审计深链进来只有编号 */
  row?: ConversationLogRow | null
  messages: MessageRow[] | null
  error?: string | null
  onRetry: () => void
  onClose: () => void
}

// 只读：能看全部过程信息，但不能重新生成与编辑
const READ_ONLY: ChatCapabilities = { ...FULL_CAPABILITIES, allowRegenerate: false, allowEdit: false }
// 与后端 conversation_service.MESSAGES_MAX 一致：接口只返回最近这么多条
const MESSAGES_MAX = 500

function FeedbackNote({ feedback }: { feedback: MessageFeedback }) {
  const like = feedback.rating === 'like'
  const Icon = like ? ThumbsUp : ThumbsDown
  const detail = [feedback.reasons.map((r) => FEEDBACK_REASON_LABELS[r] ?? r).join('、'), feedback.comment].filter(Boolean).join('；')
  return (
    <div className="flex items-start gap-2 rounded-lg px-3 py-2 text-[12.5px] leading-snug"
      style={like ? { background: 'var(--success-soft)', color: 'var(--success)' } : { background: 'var(--danger-soft)', color: 'var(--danger)' }}>
      <Icon className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
      <span className="min-w-0 break-words">用户{like ? '点了赞' : '点了踩'}{detail && `：${detail}`}</span>
    </div>
  )
}

// 被"重新生成 / 编辑"替换掉的消息：压暗并写明，否则会以为用户把同一个问题问了两遍
function Superseded({ at, children }: { at: string; children: ReactNode }) {
  return (
    <div className="flex flex-col gap-1.5 rounded-xl border border-dashed border-border p-3">
      <span className="text-[11.5px] text-muted-foreground">已被重新生成或编辑替换（{formatDateTime(at)}），用户看不到这一条</span>
      <div className="opacity-60">{children}</div>
    </div>
  )
}

function Messages({ rows, agentName }: { rows: MessageRow[]; agentName?: string }) {
  const isMobile = useIsMobile()
  const messages = toChatMessages(rows)
  return (
    <div className="flex flex-col gap-5">
      {rows.length >= MESSAGES_MAX && <p className="m-0 text-center text-[12px] text-muted-foreground">会话较长，只显示最近 {MESSAGES_MAX} 条消息</p>}
      {rows.map((row, i) => {
        // 对话页的组件显示"几分钟前"，失败的回答还没有时间；审阅要对得上日志，这里去掉它、统一在上方给具体时间
        const msg = { ...messages[i], createdAt: undefined }
        const body = row.role === 'user'
          ? <UserMessage msg={msg} isMobile={isMobile} plain />
          : (
            <div className="flex flex-col gap-2">
              <AssistantMessage msg={msg} plain capabilities={READ_ONLY} agentName={agentName} />
              {row.feedback && <FeedbackNote feedback={row.feedback} />}
            </div>
          )
        return (
          // 单条兜底：模型产出的结构不可预知，某一条渲染崩掉时只丢这一条
          <ErrorBoundary key={row.id}>
            <div className="flex flex-col gap-1.5">
              <time dateTime={row.created_at} className={`text-[11.5px] tabular-nums text-muted-foreground ${row.role === 'user' ? 'text-right' : ''}`}>{formatDateTime(row.created_at)}</time>
              {row.superseded_at ? <Superseded at={row.superseded_at}>{body}</Superseded> : body}
            </div>
          </ErrorBoundary>
        )
      })}
    </div>
  )
}

function LoadingRows() {
  return (
    <div className="flex flex-col gap-3" aria-label="正在加载消息">
      <Skeleton className="ml-auto h-9 w-1/2" />
      <Skeleton className="h-4 w-full" />
      <Skeleton className="h-4 w-4/5" />
      <Skeleton className="h-4 w-2/3" />
    </div>
  )
}

export default function ConversationLogDrawer({ open, conversationId, row, messages, error, onRetry, onClose }: Props) {
  let content: ReactNode
  if (error) content = <ErrorState message={error} onRetry={onRetry} />
  else if (!messages) content = <LoadingRows />
  else if (messages.length === 0) content = <EmptyState description="这个会话还没有消息：可能是刚创建就关闭了，或首次发送被拒绝。" />
  else content = <Messages rows={messages} agentName={row?.target_name || undefined} />

  return (
    <Drawer
      open={open}
      onClose={onClose}
      width={860}
      title={row?.title || `会话 #${conversationId ?? ''}`}
      description={row ? `会话 #${row.id} · ${row.end_user || row.username || `用户 #${row.user_id}`} · 最近活跃 ${formatDateTime(row.updated_at)}` : '只读查看'}
      extra={row && <StatusTag domain="conversationChannel" value={row.channel} />}
    >
      {content}
    </Drawer>
  )
}
