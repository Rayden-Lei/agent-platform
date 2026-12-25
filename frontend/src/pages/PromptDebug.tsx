import { useCallback, useEffect, useRef, useState } from 'react'
import { ArrowLeft, Eraser, Plus, RotateCw, Save, Undo2 } from 'lucide-react'
import { useNavigate, useParams } from 'react-router-dom'
import { Skeleton } from '@/components/shadcn/skeleton'
import { compactParams, debugPromptStream, type ModelParams } from '../api'
import ChatInput from '../components/chat/ChatInput'
import { CHAT_MESSAGE_MAX_CHARS, type Msg } from '../components/chat/types'
import EmptyState from '../components/common/EmptyState'
import ErrorState from '../components/common/ErrorState'
import ModelColumn, { type ColumnHandle, type ColumnState } from '../components/prompt/debug/ModelColumn'
import { SavePromptModal, SentPromptModal } from '../components/prompt/debug/PromptDebugModals'
import PromptDraftPanel from '../components/prompt/debug/PromptDraftPanel'
import { usePromptDraft } from '../components/prompt/debug/usePromptDraft'
import Badge from '../components/ui/Badge'
import Button from '../components/ui/Button'
import Segmented from '../components/ui/Segmented'
import { useAvailableModels } from '../hooks/useAvailableModels'
import type { DebugAsk } from '../hooks/useDebugChat'
import { useGuardedNavigate } from '../hooks/useGuardedNavigate'
import { useIsMobile } from '../hooks/useIsMobile'
import { missingVariables } from '../utils/promptVariables'

// 提示词调试台 /prompt-templates/:id/debug（docs/15 RS-12，FR-091）：左边改提示词、变量、参数，右边 1～4 个模型并排回答同一个问题。
// 不用保存就能试；提问真实调用模型，只记模型调用日志，不进会话与运行记录。顶栏与输入框钉死，左栏和每一栏对话各自滚动。
const MAX_COLUMNS = 4

export default function PromptDebug() {
  const templateId = Number(useParams().id)
  const navigate = useNavigate()
  const guardedNavigate = useGuardedNavigate()
  const compact = useIsMobile(1024)
  const draft = usePromptDraft(templateId)
  const models = useAvailableModels()
  const [pane, setPane] = useState<'draft' | 'chat'>('draft') // 窄屏两块切着看
  const [values, setValues] = useState<Record<string, string>>({})
  const [params, setParams] = useState<ModelParams>({})
  const [columns, setColumns] = useState<{ key: number; modelId: number }[]>([])
  const nextKey = useRef(1)
  const handles = useRef(new Map<number, ColumnHandle>())
  const [states, setStates] = useState<Record<number, ColumnState>>({})
  const [question, setQuestion] = useState('')
  const [sentPrompt, setSentPrompt] = useState<Msg | null>(null)
  const [saveOpen, setSaveOpen] = useState(false)

  const addColumn = (modelId: number) => setColumns((prev) => [...prev, { key: nextKey.current++, modelId }])
  // 模型列表到了先放一栏：绝大多数时候就是想马上问一句
  useEffect(() => {
    if (models.items.length) setColumns((prev) => (prev.length ? prev : [{ key: nextKey.current++, modelId: models.items[0].id }]))
  }, [models.items])

  const onState = useCallback((key: number, state: ColumnState | null) => setStates((prev) => {
    if (state) return { ...prev, [key]: state }
    const next = { ...prev }
    delete next[key]
    return next
  }), [])

  if (draft.error) {
    return (
      <div className="flex min-h-0 flex-1 flex-col overflow-auto">
        <ErrorState message={draft.error} onRetry={() => draft.reload()} />
        <div className="text-center"><Button variant="secondary" size="md" onClick={() => navigate('/prompt-templates')}>返回模板列表</Button></div>
      </div>
    )
  }
  if (!draft.base) return <div className="flex flex-col gap-3"><Skeleton className="h-12 w-full" /><Skeleton className="h-64 w-full" /></div>

  const { base, content, variables, dirty } = draft
  const missing = missingVariables(variables, values)
  const sending = Object.values(states).some((s) => s.sending)
  const blocked = !content.trim() ? '先写提示词再提问' : missing.length ? `先在${compact ? '「提示词」里' : '左边'}填必填变量：${missing.join('、')}` : ''
  const each = (fn: (column: ColumnHandle) => void) => handles.current.forEach(fn)
  const askWith = (modelId: number): DebugAsk => (message, history, handlers, signal) =>
    debugPromptStream({ content, variables, values, model_id: modelId, params: compactParams(params), message, history }, handlers, signal)
  const send = (text: string) => { setQuestion(text); each((c) => c.send(text)) }
  const clear = () => { setQuestion(''); each((c) => c.clear()) }
  // 加栏时优先挑还没在比的模型
  const nextModel = models.items.find((m) => !columns.some((c) => c.modelId === m.id)) ?? models.items[0]

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3">
      <div className="flex shrink-0 items-center justify-between gap-3 rounded-xl border border-border bg-card px-3.5 py-2.5">
        <div className="flex min-w-0 items-center gap-2">
          <Button variant="secondary" size="sm" aria-label="返回" onClick={() => guardedNavigate(`/prompt-templates?open=${templateId}`)}>
            <ArrowLeft className="size-3.5" />{compact ? '' : '返回'}
          </Button>
          <span className="truncate text-[15px] font-semibold text-foreground" title={base.name}>{base.name}</span>
          <Badge tone="neutral">v{base.version}</Badge>
          {dirty && <Badge tone="danger">未保存</Badge>}
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {dirty && <Button variant="ghost" size="sm" icon={<Undo2 className="size-3.5" />} title={`丢掉改动，回到 v${base.version}`} aria-label="还原" onClick={draft.revert}>{compact ? '' : '还原'}</Button>}
          <Button variant={dirty ? 'primary' : 'secondary'} size="sm" icon={<Save className="size-3.5" />} aria-label="保存为新版本" disabled={!dirty || !content.trim()} onClick={() => setSaveOpen(true)}>{compact ? '' : '保存为新版本'}</Button>
        </div>
      </div>

      {compact && <div className="shrink-0"><Segmented aria-label="显示哪一块" value={pane} onChange={setPane} options={[{ value: 'draft', label: '提示词' }, { value: 'chat', label: '对话' }]} /></div>}

      <div className="flex min-h-0 flex-1 gap-3">
        {/* 窄屏切走时只隐藏不卸载：两边的内容都要留着 */}
        <div className={`min-h-0 overflow-auto ${compact ? 'flex-1' : 'w-[340px] shrink-0'}`} style={{ display: compact && pane === 'chat' ? 'none' : undefined }}>
          <PromptDraftPanel content={content} onContentChange={draft.setContent} variables={variables}
            values={values} onValuesChange={setValues} params={params} onParamsChange={setParams} />
        </div>

        <div className="flex min-h-0 min-w-0 flex-1 flex-col" style={{ display: compact && pane === 'draft' ? 'none' : undefined }}>
          <div className="mb-2 flex shrink-0 flex-wrap items-center gap-1.5">
            <span className="mr-auto text-[12.5px] text-muted-foreground">{compact ? '' : '同一个问题发给每个模型，'}真实调用、计入模型消耗</span>
            <Button variant="ghost" size="sm" icon={<RotateCw className="size-3.5" />} disabled={sending || !question || !!blocked} title="改完提示词，用上一个问题让每个模型重新回答" onClick={() => each((c) => c.retry(question))}>重问</Button>
            <Button variant="ghost" size="sm" icon={<Eraser className="size-3.5" />} disabled={sending || !Object.values(states).some((s) => s.used)} onClick={clear}>清空</Button>
            <Button variant="secondary" size="sm" icon={<Plus className="size-3.5" />} disabled={!nextModel || columns.length >= MAX_COLUMNS} title={columns.length >= MAX_COLUMNS ? `最多同时比 ${MAX_COLUMNS} 个` : undefined} onClick={() => addColumn(nextModel.id)}>加一个模型</Button>
          </div>
          {models.loaded && !models.items.length ? (
            <EmptyState description="还没有启用的模型，没法试提示词" action={{ label: '去配置模型', onClick: () => guardedNavigate('/models') }} />
          ) : (
            <div className="flex min-h-0 flex-1 gap-3 overflow-x-auto">
              {columns.map((c) => (
                <ModelColumn
                  key={`${c.key}-${c.modelId}`} // 换模型 = 换一段对话：不能让新模型接着旧模型的回答往下说
                  ref={(handle) => { if (handle) handles.current.set(c.key, handle); else handles.current.delete(c.key) }}
                  modelId={c.modelId}
                  options={models.items.map((m) => ({ value: m.id, label: m.name }))}
                  onModelChange={(id) => setColumns((prev) => prev.map((x) => (x.key === c.key ? { ...x, modelId: id } : x)))}
                  onRemove={columns.length > 1 ? () => setColumns((prev) => prev.filter((x) => x.key !== c.key)) : undefined}
                  ask={askWith(c.modelId)}
                  onState={(state) => onState(c.key, state)}
                  onShowPrompt={setSentPrompt}
                />
              ))}
            </div>
          )}
          <ChatInput sending={sending} disabled={!columns.length || !!blocked} placeholder={blocked || undefined} maxLength={CHAT_MESSAGE_MAX_CHARS}
            compact={compact} onSend={send} onStop={() => each((c) => c.stop())} />
        </div>
      </div>

      <SentPromptModal msg={sentPrompt} onClose={() => setSentPrompt(null)} />
      <SavePromptModal open={saveOpen} version={base.version} onClose={() => setSaveOpen(false)} onSave={draft.save} />
    </div>
  )
}
