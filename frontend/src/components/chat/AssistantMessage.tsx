import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'
import AnswerMarkdown from './AnswerMarkdown'
import ContextCards from './ContextCards'
import FeedbackButtons from './FeedbackButtons'
import ThinkingTrace from './ThinkingTrace'
import ToolList from './ToolList'
import type { ChatCapabilities, FeedbackPayload, Msg } from './types'
import { useSpeech } from '../../hooks/useSpeech'
import { copyText } from '../../utils/clipboard'
import { formatCost, formatNumber } from '../../utils/format'
import { formatDuration, fromNow } from '../../utils/time'

// 助手消息：带明确边框与抬升底色的卡片气泡，在浅色 / 深色主题下都与消息区底板形成清晰边界。
// 顺序：头像与名称 → 回答卡片（思考过程 → 工具调用 → 回答正文 → 引用来源）→ 脚注。
// streaming 为 true 且正文为空时展示"正在生成回答…"占位。能看到哪些过程信息由 capabilities 决定（D-19）。
interface Props {
  msg: Msg
  streaming?: boolean
  capabilities: ChatCapabilities
  onShowDetails?: (msg: Msg) => void
  agentName?: string
  onRegenerate?: () => void
  // 回答反馈（仅登录对话页传；分享页 / 装配页调试不传则完全不渲染）
  onFeedback?: (payload: FeedbackPayload) => void
  onClearFeedback?: () => void
  feedbackDisabled?: boolean
  /** 本条消息的朗读标识（有真实 id 用 id，调试面板没有 id 时用列表索引的负数）；为空则不提供朗读 */
  speechId?: number
}

const ICON = {
  copy: <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"><rect x="9" y="9" width="12" height="12" rx="2" /><path d="M5 15V5a2 2 0 012-2h10" /></svg>,
  retry: <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"><path d="M3 12a9 9 0 1015.5-6.2M21 3v6h-6" /></svg>,
  // 扬声器：朗读入口
  speak: <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"><path d="M11 5 6 9H3v6h3l5 4V5z" /><path d="M15.5 8.5a5 5 0 010 7M18.5 5.5a9 9 0 010 13" /></svg>,
  // 方块：停止朗读
  stopSpeaking: <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"><rect x="6" y="6" width="12" height="12" rx="2" /></svg>,
}

// 元信息之间的分隔点：用伪元素级别的独立 span，换行时不会孤零零留在行尾
function Dot() {
  return <span aria-hidden="true" className="select-none opacity-60">·</span>
}

// 脚注上的小按钮：h-6 保证 24px 命中高度，hover 才有底色（不然一行图标按钮看着发灰）
function ToolButton({ label, onClick, icon, accent }: { label: string; onClick: () => void; icon?: ReactNode; accent?: boolean }) {
  return (
    <button
      type="button"
      onClick={onClick}
      title={label}
      aria-label={label}
      className="inline-flex h-6 min-w-6 items-center justify-center gap-1 rounded-md px-1.5 text-[12px] transition-colors hover:bg-accent"
      style={{ color: accent ? 'var(--accent)' : 'var(--fg-muted)' }}
    >
      {icon}
    </button>
  )
}

export default function AssistantMessage({ msg, streaming, capabilities, onShowDetails, agentName = '智枢', onRegenerate, onFeedback, onClearFeedback, feedbackDisabled, speechId }: Props) {
  const hasContent = msg.content.length > 0
  const speech = useSpeech()
  // 只朗读完整回答：流式过程中内容还在变，读半截再重来不如等答完（也避免和"正在生成"抢注意力）
  const speaking = speechId != null && speech.currentId === speechId
  const canSpeak = speech.available && hasContent && !streaming && speechId != null
  const usageText = capabilities.showUsage && msg.usage?.total_tokens
    ? `${formatNumber(msg.usage.total_tokens)} tokens`
    : ''
  // 输入 / 输出分开只放在 title 里：脚注默认只显示总量，鼠标悬停看明细
  const usageTitle = msg.usage?.total_tokens
    ? `输入 ${formatNumber(msg.usage.prompt_tokens ?? 0)} · 输出 ${formatNumber(msg.usage.completion_tokens ?? 0)}`
    : undefined
  const m = capabilities.showDebugMeta ? msg.metrics : undefined
  const debugText = m
    ? [m.first_token_ms != null ? `首字 ${formatDuration(m.first_token_ms)}` : '', `总 ${formatDuration(m.latency_ms)}`,
      m.retrieval_ms ? `检索 ${formatDuration(m.retrieval_ms)}` : '', m.cost != null ? `成本 ${formatCost(m.cost)}` : ''].filter(Boolean).join(' · ')
    : ''

  const hasProcessInfo = !!(msg.reasoning || msg.tools?.length || msg.citations?.length || msg.kbUnsearchable?.length)

  return (
    <div className="flex flex-col gap-1.5 max-w-full">
      {/* 头像与名称：头像取智能体名首字，颜色由主题 accent 决定 */}
      <div className="flex items-center gap-2">
        <span
          className="w-5 h-5 rounded-full flex items-center justify-center text-[11px] font-semibold shrink-0"
          style={{ background: 'var(--accent)', color: 'var(--accent-fg)' }}
          aria-hidden="true"
        >
          {agentName.slice(0, 1)}
        </span>
        <span className="text-[12px] font-medium tracking-wide" style={{ color: 'var(--fg-muted)' }}>{agentName}</span>
      </div>

      {/* 回答卡片容器：独立底色 + 明确边框 + 轻投影，解决长回答无边界、混入背景的问题 */}
      <div
        className="flex min-w-0 flex-col gap-2.5 rounded-xl px-4 py-3"
        style={{
          background: 'var(--bg-elev)',
          border: '1px solid var(--border-strong)',
          boxShadow: 'var(--shadow-card)',
        }}
      >
        <ThinkingTrace citations={msg.citations} kbUnsearchable={msg.kbUnsearchable} tools={msg.tools} reasoning={msg.reasoning}
          running={streaming && !hasContent} streaming={streaming} />
        <ToolList tools={msg.tools} showDetails={capabilities.showToolDetails} />

        {hasContent ? (
          <AnswerMarkdown content={msg.content} citations={capabilities.showCitations ? msg.citations : undefined} />
        ) : streaming ? (
          <div className="text-[13px]" style={{ color: 'var(--fg-subtle)' }}>正在生成回答…</div>
        ) : !hasProcessInfo ? (
          <div className="text-[13px]" style={{ color: 'var(--fg-subtle)' }}>已停止生成</div>
        ) : null}

        {capabilities.showCitations && <ContextCards citations={msg.citations} />}
      </div>

      {/* 脚注：紧贴卡片下方紧凑排列，元信息在前、操作紧跟其后 */}
      {!streaming && (hasContent || msg.usage) && (
        <div className="usage-footer flex flex-wrap items-center gap-x-1.5 gap-y-1 px-0.5 text-[11.5px] leading-none" style={{ color: 'var(--fg-subtle)' }}>
          {debugText && <span className="tabular-nums">{debugText}</span>}
          {debugText && usageText && <Dot />}
          {usageText && <span className="tabular-nums" title={usageTitle}>{usageText}</span>}
          {msg.createdAt && (
            <>
              {(debugText || usageText) && <Dot />}
              <span>{fromNow(msg.createdAt)}</span>
            </>
          )}

          <span className="mx-1 h-3 w-px shrink-0" style={{ background: 'var(--border)' }} aria-hidden="true" />

          {capabilities.showDebugMeta && onShowDetails && (msg.trace?.length || msg.prompt) ? (
            <ToolButton label="详情" onClick={() => onShowDetails(msg)} accent />
          ) : null}
          {msg.runId && capabilities.showRunLink && (
            <Link
              to={`/runs/${msg.runId}`}
              className="inline-flex h-6 items-center rounded-md px-1.5 text-[12px] transition-colors hover:bg-accent"
              style={{ color: 'var(--accent)' }}
            >
              运行记录
            </Link>
          )}
          {onRegenerate && (
            <ToolButton label="重新生成" onClick={onRegenerate} icon={ICON.retry} />
          )}
          <ToolButton label="复制回答" onClick={() => copyText(msg.content)} icon={ICON.copy} />
          {canSpeak && speechId != null && (
            <ToolButton
              label={speaking ? '停止朗读' : '朗读'}
              onClick={() => (speaking ? speech.stop() : speech.speak(speechId, msg.content))}
              icon={speaking ? ICON.stopSpeaking : ICON.speak}
              accent={speaking}
            />
          )}
          {onFeedback && onClearFeedback && (
            <FeedbackButtons value={msg.feedback} disabled={feedbackDisabled} onSubmit={onFeedback} onClear={onClearFeedback} />
          )}
        </div>
      )}
    </div>
  )
}
