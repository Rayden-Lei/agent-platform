import { useEffect, useMemo } from 'react'
import { MessagesSquare } from 'lucide-react'
import { Link, useParams } from 'react-router-dom'
import Button from '../../components/ui/Button'
import ChatPanel from '../../components/chat/ChatPanel'
import ConversationList from '../../components/chat/ConversationList'
import ChatWorkspace, { ChatSidebarBody } from '../../components/chat/ChatWorkspace'
import ChatWelcome, { AGENT_STARTERS } from '../../components/chat/ChatWelcome'
import { useAttachmentDraft } from '../../components/chat/useAttachmentDraft'
import { useChatStream } from '../../components/chat/useChatStream'
import { useConversationActions } from '../../components/chat/useConversationActions'
import { useMessageFeedback } from '../../components/chat/useMessageFeedback'
import { useSuggestions } from '../../components/chat/useSuggestions'
import { useConversations } from '../../hooks/useConversations'
import { useTitleWatch } from '../../hooks/useTitleWatch'
import { useConversationMessages } from '../../components/chat/useConversationMessages'
import { useIsMobile } from '../../hooks/useIsMobile'
import { useQueryState } from '../../hooks/useQueryState'
import { useAsyncData } from '../../hooks/useAsyncData'
import { useAuth } from '../../store/auth'
import { visibleNavItems } from '../../constants/nav'
import { chatAgentStream, getAvailableAgent, type ChatTransport } from '../../api'
import { CHAT_MESSAGE_MAX_CHARS, FULL_CAPABILITIES, type ChatCapabilities } from '../../components/chat/types'

// 智能体对话：对象在进入时已经确定，页面里不再提供"换智能体"的下拉 —— 要换就回列表点另一个。
// 左侧是智能体信息卡 + 它的会话，右侧是对话；模型由智能体配置决定，不在对话里换。
const QUERY_DEFAULTS: { conversation?: string } = { conversation: undefined }

export default function AgentChatPage() {
  const { id } = useParams()
  const agentId = Number(id)
  const isMobile = useIsMobile()
  const role = useAuth((s) => s.user?.role)
  const canViewRuns = visibleNavItems(role).some((item) => item.key === '/runs')
  const capabilities = useMemo<ChatCapabilities>(
    () => (canViewRuns ? FULL_CAPABILITIES : { ...FULL_CAPABILITIES, showRunLink: false, showToolDetails: false }),
    [canViewRuns],
  )

  const { data: agent, loading: agentLoading, error: agentError, reload: reloadAgent } = useAsyncData(
    () => getAvailableAgent(agentId), [agentId], { errorText: '加载智能体失败' },
  )

  const [query, setQuery] = useQueryState(QUERY_DEFAULTS)
  const conversationId = query.conversation ? Number(query.conversation) : null

  const list = useConversations({ kind: 'agent', targetId: agentId, enabled: Number.isFinite(agentId) })
  const { messages, setMessages, loading, adopt } = useConversationMessages(conversationId)
  const watchTitle = useTitleWatch(list.replace)
  const { request: requestSuggestions, cancel: cancelSuggestions } = useSuggestions(setMessages)

  const transport = useMemo<ChatTransport | undefined>(
    () => (agent ? (payload, handlers, signal) => chatAgentStream(agentId, payload, handlers, signal) : undefined),
    [agent, agentId],
  )
  const stream = useChatStream(messages, setMessages, {
    transport,
    conversationId,
    // 先 adopt 再写地址栏：新会话的消息已经在内存里，id 变化时不要清空重拉
    onConversationCreated: (id) => { adopt(id); setQuery({ conversation: String(id) }); list.reload() },
    onAnswered: (evt) => {
      if (!evt.conversation_id) return
      if (evt.title_pending) watchTitle(evt.conversation_id)
      if (agent?.suggested_questions && evt.message_id) void requestSuggestions(evt.conversation_id, evt.message_id)
    },
  })
  // 又发了新消息：上一条回答的追问建议不用再等了
  useEffect(() => { if (stream.sending) cancelSuggestions() }, [stream.sending, cancelSuggestions])

  const attachments = useAttachmentDraft(agentId, !!agent?.allow_attachments)

  const newConversation = () => { setQuery({ conversation: undefined }); setMessages([]) }
  const convActions = useConversationActions({ reload: list.reload, onDeleted: (id) => { if (id === conversationId) newConversation() } })
  const feedback = useMessageFeedback(setMessages, conversationId)

  // 智能体不存在 / 未发布 / 已下线：给一个明确的出口，不留在空壳页面上
  if (agentError) {
    return (
      <div className="flex min-h-0 flex-1 items-center justify-center">
        <div className="flex max-w-[420px] flex-col items-center gap-3 rounded-2xl px-6 py-8 text-center" style={{ background: 'var(--bg-elev)', border: '1px solid var(--border)' }}>
          <MessagesSquare className="size-7" style={{ color: 'var(--fg-subtle)' }} aria-hidden="true" />
          <p className="m-0 text-[13.5px]" style={{ color: 'var(--fg-muted)' }}>{agentError}</p>
          <div className="flex items-center gap-2">
            <Button size="sm" variant="secondary" onClick={() => reloadAgent()}>重试</Button>
            <Link to="/agents"><Button size="sm" variant="secondary">返回智能体列表</Button></Link>
          </div>
        </div>
      </div>
    )
  }

  const header = (
    <div className="flex w-full items-center gap-3">
      <span
        className="flex size-8 shrink-0 items-center justify-center rounded-[10px] text-[13px] font-semibold sm:size-9 sm:rounded-[11px] sm:text-[14px]"
        style={{ background: 'var(--accent)', color: 'var(--accent-fg)' }}
        aria-hidden="true"
      >
        {(agent?.name ?? '智').slice(0, 1)}
      </span>
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2">
          <span className="truncate text-[15px] font-semibold" style={{ color: 'var(--fg)' }}>{agent?.name ?? '加载中…'}</span>
          <span className="shrink-0 rounded-full px-2 py-0.5 text-[10.5px] max-sm:hidden" style={{ background: 'var(--accent-soft)', color: 'var(--accent)' }}>智能体</span>
        </div>
        <div className="mt-0.5 hidden truncate text-[12px] sm:block" style={{ color: 'var(--fg-muted)' }}>
          {agent?.description || '和这个智能体开始一段新对话'}
        </div>
      </div>
    </div>
  )

  // 配了开场白或开场问题就只显示作者配的；两样都没配才用中性的兜底问题（加载完再判断，避免兜底问题闪一下）
  const hasOpening = !!agent && (!!agent.opening_statement || agent.starter_questions.length > 0)
  const welcome = (
    <ChatWelcome
      // 有开场白时标题只留名称：开场白通常自己就会打招呼
      title={!agent ? '正在加载智能体…' : agent.opening_statement ? agent.name : `你好，我是「${agent.name}」`}
      description={agent?.opening_statement ? undefined : (agent?.description || '直接输入问题，回答会显示在这里。')}
      opening={agent?.opening_statement}
      icon={<MessagesSquare className="size-6" />}
      starters={!agent ? [] : hasOpening ? agent.starter_questions : AGENT_STARTERS}
      onPickStarter={stream.send}
      disabled={!agent || stream.sending}
      hint={!agent?.allow_attachments ? '支持 Markdown、引用来源与工具调用'
        : isMobile ? '可以先上传文档或表格，再就着内容提问' : '可以把文档或表格拖进来，再就着内容提问'}
    />
  )

  const sidebar = (
    <ChatSidebarBody isMobile={isMobile}>
      <div
        className="flex shrink-0 items-start gap-2.5 rounded-xl p-2.5"
        style={{ background: 'var(--bg-elev)', border: '1px solid var(--border)' }}
      >
        <span
          className="flex size-8 shrink-0 items-center justify-center rounded-[10px] text-[13px] font-semibold"
          style={{ background: 'var(--accent)', color: 'var(--accent-fg)' }}
          aria-hidden="true"
        >
          {(agent?.name ?? '智').slice(0, 1)}
        </span>
        <div className="min-w-0 flex-1">
          <div className="truncate text-[12.5px] font-semibold" style={{ color: 'var(--fg)' }}>{agent?.name ?? '加载中…'}</div>
          <div className="mt-0.5 line-clamp-2 text-[11px] leading-relaxed" style={{ color: 'var(--fg-subtle)' }}>
            {agentLoading ? '正在读取…' : (agent?.description || '智能体')}
          </div>
        </div>
      </div>

      <ConversationList
        conversations={list.conversations} total={list.total} currentId={conversationId} q={list.q} onSearch={list.setQ}
        error={list.error} loading={list.loading} onRetry={list.reload}
        onSelect={(id) => setQuery({ conversation: String(id) })}
        onNew={newConversation}
        onLoadMore={list.loadMore}
        onDelete={convActions.remove}
        onRename={convActions.rename} onTogglePin={convActions.togglePin}
        onExport={convActions.download} onBatchDelete={convActions.runBatchDelete}
        emptyText="还没有和这个智能体的对话"
      />
    </ChatSidebarBody>
  )

  const chatArea = (
    <ChatPanel
      surface="workspace"
      header={header}
      messages={messages}
      sending={stream.sending}
      loading={loading}
      emptyHint={welcome}
      isMobile={isMobile}
      inputDisabled={!agent}
      maxLength={CHAT_MESSAGE_MAX_CHARS}
      capabilities={capabilities}
      agentName={agent?.name}
      // 手机没有 Shift 键，键位提示只在桌面显示
      inputPlaceholder={agent ? (isMobile ? '输入消息' : '输入消息，Enter 发送，Shift+Enter 换行') : '智能体加载中…'}
      attachments={attachments}
      onSend={stream.send} onStop={stream.stop} onRegenerate={stream.regenerate} onEdit={stream.edit}
      onFeedback={feedback.submit} onClearFeedback={feedback.clear} feedbackPendingIds={feedback.pendingIds}
      onPickSuggestion={agent?.suggested_questions ? (question) => stream.send(question) : undefined}
    />
  )

  // 手机上不再切到会话列表：找会话走导航抽屉的"搜索对话 + 最近对话"（layout/MobileNavRecent），头部不再放"会话"按钮
  return <ChatWorkspace sidebar={sidebar} isMobile={isMobile} showList={false}>{chatArea}</ChatWorkspace>
}
