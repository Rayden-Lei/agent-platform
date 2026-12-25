import { useEffect, useImperativeHandle, type Ref } from 'react'
import { X } from 'lucide-react'
import AgentPicker from '../../chat/AgentPicker'
import MessageList from '../../chat/MessageList'
import { MINIMAL_CAPABILITIES, type Msg } from '../../chat/types'
import Button from '../../ui/Button'
import { useDebugChat, type DebugAsk } from '../../../hooks/useDebugChat'

// 调试台右侧的一栏：一个模型、一段自己的对话。提问由页面统一发给每一栏，各栏互不等待，一个失败不影响其他。
// 对话状态放在栏里而不是页面上：几个模型同时逐字输出时，只重画自己这一栏
const CAPABILITIES = { ...MINIMAL_CAPABILITIES, showUsage: true, allowRegenerate: true, showDebugMeta: true }

export interface ColumnHandle { send: (text: string) => void; stop: () => void; clear: () => void; retry: (question: string) => void }
export interface ColumnState { sending: boolean; used: boolean }

interface Props {
  ref: Ref<ColumnHandle>
  modelId: number
  options: { value: number; label: string }[]
  onModelChange: (id: number) => void
  /** 只剩一栏时不给关 */
  onRemove?: () => void
  ask: DebugAsk
  onState: (state: ColumnState | null) => void
  onShowPrompt: (msg: Msg) => void
}

export default function ModelColumn({ ref, modelId, options, onModelChange, onRemove, ask, onState, onShowPrompt }: Props) {
  const chat = useDebugChat(ask)
  const { sending } = chat
  const used = chat.messages.length > 0
  useImperativeHandle(ref, () => ({
    send: chat.send,
    stop: chat.stop,
    clear: chat.clear,
    // 问过的重答上一问；刚加进来还没问过的，拿同一个问题补上，几栏才比得起来
    retry: (question) => { if (used) chat.regenerate(); else chat.send(question) },
  }))
  useEffect(() => { onState({ sending, used }) }, [sending, used]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => () => onState(null), []) // eslint-disable-line react-hooks/exhaustive-deps

  const name = options.find((o) => o.value === modelId)?.label ?? '这个模型'
  return (
    <section aria-label={name} className="flex min-h-0 min-w-[264px] flex-1 flex-col overflow-hidden rounded-xl border border-border bg-card shadow-(--shadow-card)">
      <div className="flex shrink-0 items-center gap-1.5 border-b border-border px-2.5 py-2">
        <div className="min-w-0 flex-1"><AgentPicker value={modelId} options={options} onChange={onModelChange} placeholder="选择模型" /></div>
        {onRemove && <Button variant="ghost" size="sm" aria-label={`移除 ${name}`} title="移除这一栏" onClick={onRemove}><X className="size-3.5" /></Button>}
      </div>
      <MessageList
        messages={chat.messages}
        sending={sending}
        // 一栏只有两三百像素宽：用窄屏的内边距，回答直接排版、不套气泡，把宽度留给正文
        isMobile
        plain
        emptyHint={<span className="block text-center text-[13px] leading-relaxed">在下面提问，{name} 会按提示词回答</span>}
        capabilities={CAPABILITIES}
        agentName={name}
        onRegenerate={chat.regenerate}
        onShowDetails={onShowPrompt}
      />
    </section>
  )
}
