import { useEffect, useMemo, useState } from 'react'
import { Bot } from 'lucide-react'
import ChatPanel from '../../components/chat/ChatPanel'
import ConversationList from '../../components/chat/ConversationList'
import AgentPicker from '../../components/chat/AgentPicker'
import ChatWorkspace, { ChatSidebarBody } from '../../components/chat/ChatWorkspace'
import ChatWelcome, { MODEL_STARTERS } from '../../components/chat/ChatWelcome'
import ThinkingEffortPicker, { type ThinkingEffort } from '../../components/chat/ThinkingEffortPicker'
import { useChatStream } from '../../components/chat/useChatStream'
import { useConversationActions } from '../../components/chat/useConversationActions'
import { useMessageFeedback } from '../../components/chat/useMessageFeedback'
import { useConversations } from '../../hooks/useConversations'
import { useTitleWatch } from '../../hooks/useTitleWatch'
import { useConversationMessages } from '../../components/chat/useConversationMessages'
import { useIsMobile } from '../../hooks/useIsMobile'
import { useQueryState } from '../../hooks/useQueryState'
import { useAvailableModels } from '../../hooks/useAvailableModels'
import { useAuth } from '../../store/auth'
import { visibleNavItems } from '../../constants/nav'
import { chatModelStream, type ChatTransport } from '../../api'
import { CHAT_MESSAGE_MAX_CHARS, FULL_CAPABILITIES, type ChatCapabilities } from '../../components/chat/types'

// 模型对话：直接和某个已启用的模型聊天，没有工具与知识库。
// 模型选择器放在输入坞里（对话时随手可换），左侧只留该模型的会话；换模型等于换一整套上下文，清空当前会话。
const QUERY_DEFAULTS: { model?: string; conversation?: string } = { model: undefined, conversation: undefined }

export default function ChatModelPage() {
  const isMobile = useIsMobile()
  const role = useAuth((s) => s.user?.role)
  const canViewRuns = visibleNavItems(role).some((item) => item.key === '/runs')
  const capabilities = useMemo<ChatCapabilities>(
    () => (canViewRuns ? FULL_CAPABILITIES : { ...FULL_CAPABILITIES, showRunLink: false, showToolDetails: false }),
    [canViewRuns],
  )

  const [query, setQuery] = useQueryState(QUERY_DEFAULTS)
  const conversationId = query.conversation ? Number(query.conversation) : null
  const modelId = query.model ? Number(query.model) : undefined
  const { items: models, loaded: modelsLoaded } = useAvailableModels(true)
  const [effort, setEffort] = useState<ThinkingEffort>('auto')

  // 只带类型不带模型时落到第一个可用模型（与拆分前一致），否则页面会停在一个"未选择"的空壳
  useEffect(() => {
    if (modelId || !modelsLoaded) return
    const first = models[0]
    if (first) setQuery({ model: String(first.id) })
  }, [modelId, modelsLoaded, models, setQuery])

  const list = useConversations({ kind: 'model', targetId: modelId, enabled: !!modelId })
  const { messages, setMessages, loading, adopt } = useConversationMessages(conversationId)
  const watchTitle = useTitleWatch(list.replace)

  const transport = useMemo<ChatTransport | undefined>(
    () => (modelId ? (payload, handlers, signal) => chatModelStream(modelId, payload, handlers, signal) : undefined),
    [modelId],
  )
  const stream = useChatStream(messages, setMessages, {
    transport,
    conversationId,
    // 先 adopt 再写地址栏：新会话的消息已经在内存里，id 变化时不要清空重拉
    onConversationCreated: (id) => { adopt(id); setQuery({ conversation: String(id) }); list.reload() },
    onAnswered: (evt) => { if (evt.title_pending && evt.conversation_id) watchTitle(evt.conversation_id) },
  })

  const newConversation = () => { setQuery({ conversation: undefined }); setMessages([]) }
  const convActions = useConversationActions({ reload: list.reload, onDeleted: (id) => { if (id === conversationId) newConversation() } })
  const feedback = useMessageFeedback(setMessages, conversationId)

  const current = models.find((m) => m.id === modelId)
  // 只有声明了 reasoning 能力的模型才显示思考强度：其余模型的上游不认这个参数，摆出来只会点了报错
  const supportsReasoning = !!current?.capabilities?.includes('reasoning')

  const switchModel = (id: number) => {
    setQuery({ model: String(id), conversation: undefined })
    setMessages([])
  }

  const header = (
    <div className="flex w-full items-center gap-3">
      <span
        className="flex size-8 shrink-0 items-center justify-center rounded-[10px] text-[13px] font-semibold sm:size-9 sm:rounded-[11px] sm:text-[14px]"
        style={{ background: 'var(--accent)', color: 'var(--accent-fg)' }}
        aria-hidden="true"
      >
        {(current?.name ?? '模').slice(0, 1)}
      </span>
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2">
          <span className="truncate text-[15px] font-semibold" style={{ color: 'var(--fg)' }}>{current?.name ?? '未选择模型'}</span>
          <span className="shrink-0 rounded-full px-2 py-0.5 text-[10.5px] max-sm:hidden" style={{ background: 'var(--accent-soft)', color: 'var(--accent)' }}>模型</span>
        </div>
        <div className="mt-0.5 hidden truncate text-[12px] sm:block" style={{ color: 'var(--fg-muted)' }}>
          {current ? `${current.provider} · ${current.model_name}` : '选择一个模型开始对话'}
        </div>
      </div>
    </div>
  )

  const tools = (
    <>
      <AgentPicker
        variant="inline"
        value={modelId ?? null}
        options={models.map((m) => ({ value: m.id, label: m.name }))}
        onChange={switchModel}
        placeholder="选择模型"
        emptyText="还没有启用的模型"
      />
      {supportsReasoning && <ThinkingEffortPicker value={effort} onChange={setEffort} disabled={stream.sending} />}
    </>
  )

  const welcome = (
    <ChatWelcome
      title="有什么可以帮你？"
      description={current ? `当前使用 ${current.name}（${current.model_name}）` : '先在下方选择一个模型'}
      icon={<Bot className="size-6" />}
      starters={MODEL_STARTERS}
      onPickStarter={stream.send}
      disabled={!modelId || stream.sending}
      hint="支持 Markdown、代码块与公式"
    />
  )

  const sidebar = (
    <ChatSidebarBody isMobile={isMobile}>
      <ConversationList
        conversations={list.conversations} total={list.total} currentId={conversationId} q={list.q} onSearch={list.setQ}
        error={list.error} loading={list.loading} onRetry={list.reload}
        onSelect={(id) => setQuery({ conversation: String(id) })}
        onNew={newConversation}
        onLoadMore={list.loadMore}
        onDelete={convActions.remove}
        onRename={convActions.rename} onTogglePin={convActions.togglePin}
        onExport={convActions.download} onBatchDelete={convActions.runBatchDelete}
        emptyText="还没有和这个模型的对话"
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
      inputDisabled={!modelId}
      maxLength={CHAT_MESSAGE_MAX_CHARS}
      capabilities={capabilities}
      agentName={current?.name}
      tools={tools}
      // 手机没有 Shift 键，键位提示只在桌面显示
      inputPlaceholder={!modelId ? '先选择一个模型' : (isMobile ? '输入消息' : '输入消息，Enter 发送，Shift+Enter 换行')}
      onSend={stream.send} onStop={stream.stop} onRegenerate={stream.regenerate} onEdit={stream.edit}
      onFeedback={feedback.submit} onClearFeedback={feedback.clear} feedbackPendingIds={feedback.pendingIds}
    />
  )

  // 手机上不再切到会话列表：找会话走导航抽屉的"搜索对话 + 最近对话"（layout/MobileNavRecent），头部不再放"会话"按钮
  return <ChatWorkspace sidebar={sidebar} isMobile={isMobile} showList={false}>{chatArea}</ChatWorkspace>
}
