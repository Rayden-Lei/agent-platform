import { useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { ArrowDown } from 'lucide-react'
import AssistantMessage from './AssistantMessage'
import SuggestedQuestions from './SuggestedQuestions'
import UserMessage from './UserMessage'
import ErrorBoundary from '../common/ErrorBoundary'
import type { ChatCapabilities, FeedbackPayload, Msg } from './types'

// 消息流：居中定宽阅读列（宽屏不撑满整屏），用户消息右对齐（UserMessage，带复制 / 编辑），助手消息左对齐卡片气泡；新消息到达自动滚到底。
//
// 滚动策略（2026-11-05 修）：
// ① 用 layout effect 直接改 scrollTop，不用 scrollIntoView —— 后者带 behavior:'smooth' 时，
//    切进一个长会话会从顶部一路平滑滑到底，肉眼就是"所有聊天都要滚一遍"。
// ② 流式输出时回答高度一直在涨，只监听 messages.length 不够（长度没变、内容在变），
//    所以每次渲染都重新钉底，回答才不会顶到输入框下面。
// ③ 用户往上翻看历史时不抢滚动，回到底部附近才重新吸附。
interface Props {
  messages: Msg[]
  sending: boolean
  isMobile: boolean
  loading?: boolean
  emptyHint: ReactNode
  capabilities: ChatCapabilities
  agentName?: string
  onShowDetails?: (msg: Msg) => void
  onRegenerate?: () => void
  /** 编辑某个已落库的问题后重答（docs/15 CH-06）；不传则用户消息上没有"编辑" */
  onEdit?: (messageId: number, text: string) => void
  /** 编辑框的字数上限，与输入坞一致 */
  maxLength?: number
  onFeedback?: (msg: Msg, payload: FeedbackPayload) => void
  onClearFeedback?: (msg: Msg) => void
  /** 正在提交反馈的消息 id：只禁用这几条的赞 / 踩，别的回答不受影响 */
  feedbackPendingIds?: ReadonlySet<number>
  /** 点了最后一条回答下面的追问建议（docs/15 CH-16）；不传就不显示建议 */
  onPickSuggestion?: (question: string) => void
  /** 工作台版：助手回答直接排版（不套气泡卡片）、用户消息改用浅底气泡、阅读列收窄到 760px */
  plain?: boolean
}

// 距底部多少像素内算"还贴着底"：留一点余量，不然滚轮一格就掉出吸附
const STICK_THRESHOLD = 48

export default function MessageList({ messages, sending, isMobile, loading, emptyHint, capabilities, agentName, plain, onShowDetails, onRegenerate, onEdit, maxLength, onFeedback, onClearFeedback, feedbackPendingIds, onPickSuggestion }: Props) {
  const scrollRef = useRef<HTMLDivElement>(null)
  // 是否跟随底部；用户手动上滚后置 false，回到底部附近恢复
  const stickRef = useRef(true)
  // 首条消息指纹：换会话 / 重新加载历史时整批消息都换了，靠它判断"这是一次整体替换"
  const headRef = useRef('')
  const lenRef = useRef(0)
  const loadingRef = useRef(false)
  // "回到底部"按钮是否显示。只在跨过阈值时 setState：每个 scroll 事件都 set 会让整列消息跟着重渲染
  const [showJump, setShowJump] = useState(false)
  const showJumpRef = useRef(false)

  const head = messages[0] ? messages[0].role + ':' + messages[0].content.slice(0, 20) : ''

  // 按钮显隐与吸附判定用同一套距离：离开底部（≥ STICK_THRESHOLD）且内容真的能滚时才浮出来
  const syncShowJump = (el: HTMLDivElement) => {
    const distance = el.scrollHeight - el.scrollTop - el.clientHeight
    const next = distance >= STICK_THRESHOLD && el.scrollHeight > el.clientHeight
    if (next === showJumpRef.current) return
    showJumpRef.current = next
    setShowJump(next)
  }

  // 不用 deps 数组：内容增长（流式）不会改变 messages.length，必须每次渲染都检查
  useLayoutEffect(() => {
    const el = scrollRef.current
    if (!el) return
    // 换会话 / 重新拉历史：重新开始吸附底部（否则在上一个会话里往上翻过，新会话就不会滚到底）
    if (loading && !loadingRef.current) {
      stickRef.current = true
      headRef.current = ''
    }
    loadingRef.current = !!loading
    if (head !== headRef.current) {
      headRef.current = head
      stickRef.current = true
      if (!head) el.scrollTop = 0 // 刚清空（新对话）：从开场白的第一行开始看
    }
    // 空态是从上往下读的开场白，不是消息流：不钉底，否则长开场白一打开就停在末尾
    if (messages.length === 0) {
      lenRef.current = 0
      return
    }
    if (messages.length !== lenRef.current) {
      const grew = messages.length > lenRef.current
      lenRef.current = messages.length
      // 自己刚发出一条消息：无论之前翻到哪儿都跟到底部
      if (grew && messages[messages.length - 1]?.role === 'user') stickRef.current = true
    }
    if (stickRef.current) {
      el.scrollTop = el.scrollHeight
      syncShowJump(el)
    }
  })

  const onScroll = () => {
    const el = scrollRef.current
    if (!el) return
    stickRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < STICK_THRESHOLD
    syncShowJump(el)
  }

  // 直接跳到最底部，不用 behavior:'smooth'：平滑滚动途中 onScroll 会把 stickRef 重新算成 false，
  // 流式内容继续增长时就不再跟随（与文件顶部注释 ① 同一类问题）
  const jumpToBottom = () => {
    const el = scrollRef.current
    if (!el) return
    el.scrollTop = el.scrollHeight
    stickRef.current = true
    syncShowJump(el)
  }

  return (
    // 按钮放在滚动容器之外的相对定位包裹层里：放进滚动内容会算进 scrollHeight，"离底距离"判定会跟着抖
    // chat-scroll-area：移动端工作台在 styles.css 里给它加上下两道渐隐，消息滚到对话头 / 输入坞边缘时淡出而不是被硬切
    <div className="chat-scroll-area relative flex-1 flex flex-col" style={{ minHeight: 0 }}>
      <div
        ref={scrollRef}
        onScroll={onScroll}
        className="flex-1 overflow-auto"
        style={{ minHeight: 0 }}
      >
        {/* 居中定宽阅读列：与底部 ChatInput 对齐（内容净宽上限 880px），避免大屏下单行百字过宽 */}
        <div
          className="box-border mx-auto flex min-h-full w-full flex-col gap-5 sm:gap-6"
          style={{
            maxWidth: isMobile ? '100%' : (plain ? 760 : 880),
            // 手机工作台上下内边距与 styles.css 里 .chat-scroll-area 的上下渐隐高度配套，改一边要同步另一边
            padding: isMobile ? (plain ? '16px 16px 20px' : '16px 16px') : (plain ? '20px 24px 16px' : '24px 30px 20px'),
          }}
        >
          {messages.length === 0 && !loading && (
            // 工作台空态：桌面贴顶（右侧阅读列很高，居中会离输入坞太远）；手机上垂直居中，首屏不会上半截挤着、下半截空着
            <div className={`flex-1 flex ${plain && !isMobile ? 'items-start justify-start' : 'items-center justify-center'}`}>
              <div className={plain ? 'w-full' : 'w-full text-center'} style={{ color: 'var(--fg-subtle)' }}>{emptyHint}</div>
            </div>
          )}
          {loading && messages.length === 0 && (
            <div className="flex flex-col gap-3">
              {[0, 1, 2].map((i) => (
                <span key={i} className="block h-3 rounded" style={{ background: 'var(--bg-soft)', width: i === 1 ? '72%' : '88%' }} />
              ))}
            </div>
          )}

          {/* 短会话时把消息推到底部：一轮对话悬在页面顶部会像文档预览，贴在输入框上方才像聊天 */}
          {messages.length > 0 && <div className="flex-1" aria-hidden="true" />}

          {messages.map((m, i) => {
            // 只有"最后一条且正在发送中的 assistant 消息"才算流式中，驱动脉冲与占位文案
            const isStreaming = i === messages.length - 1 && sending && m.role === 'assistant'
            // key 用索引，不用 m.id：流式时 assistant 还没有 id（key=i），流结束时 onDone 赋上真实 id（key=160），
            // React 会把整棵子树当成新组件重挂 —— Markdown 重新解析重排，肉眼就是"回答完闪一下"。
            // 消息只会在尾部追加 / 替换最后一条 / 整体清空重载，索引始终稳定。
            if (m.role === 'user') {
              // 编辑要有服务端 id（刚发出、还没拿到 id 的问题不能编辑），生成过程中一律不给编辑
              const messageId = m.id
              return (
                <UserMessage
                  key={i}
                  msg={m}
                  isMobile={isMobile}
                  plain={plain}
                  maxLength={maxLength}
                  onEdit={onEdit && messageId != null && !sending ? (text) => onEdit(messageId, text) : undefined}
                />
              )
            }
            return (
              <div key={i} className="shrink-0" style={{ maxWidth: isMobile ? '100%' : 780 }}>
                {/* 单条消息兜底：模型产出的结构不可预知（Markdown、公式、引用标记），
                    某一条渲染崩掉时只丢这一条，页面与输入框都还在 */}
                <ErrorBoundary>
                  <AssistantMessage
                    msg={m}
                    plain={plain}
                    streaming={isStreaming}
                    capabilities={capabilities}
                    onShowDetails={onShowDetails}
                    agentName={agentName}
                    // 只有最后一条回答能重新生成：重新生成永远作用于"最后一个问题"，挂在更早的回答上点了却重答最新一轮，
                    // 使用者会以为那条旧回答被换掉了（2026-12-14 反馈）
                    onRegenerate={isStreaming || i !== messages.length - 1 ? undefined : onRegenerate}
                    onFeedback={isStreaming || !onFeedback ? undefined : (payload) => onFeedback(m, payload)}
                    onClearFeedback={isStreaming || !onClearFeedback ? undefined : () => onClearFeedback(m)}
                    feedbackDisabled={!!m.id && !!feedbackPendingIds?.has(m.id)}
                    speechId={m.id ?? -(i + 1)}
                  />
                </ErrorBoundary>
                {onPickSuggestion && !sending && i === messages.length - 1 && !!m.suggestions?.length && (
                  <SuggestedQuestions questions={m.suggestions} onPick={onPickSuggestion} />
                )}
              </div>
            )
          })}
        </div>
      </div>

      {/* 用户往上翻看历史后，给一个明确的回到底部入口；流式回答写完也需要它把视线带回最新内容 */}
      {showJump && messages.length > 0 && (
        <button
          type="button"
          onClick={jumpToBottom}
          aria-label="回到底部"
          className="absolute bottom-3 left-1/2 z-[2] inline-flex -translate-x-1/2 items-center gap-1.5 rounded-full px-3 py-1.5 text-[12px] outline-none transition-colors hover:bg-accent focus-visible:ring-[3px] focus-visible:ring-ring/50 [@media(pointer:coarse)]:min-h-11 [@media(pointer:coarse)]:min-w-11 [@media(pointer:coarse)]:justify-center"
          style={{ background: 'var(--bg-elev)', color: 'var(--fg-muted)', border: '1px solid var(--border-strong)', boxShadow: 'var(--shadow)' }}
        >
          <ArrowDown className="size-3.5" aria-hidden="true" />
          回到底部
        </button>
      )}
    </div>
  )
}
