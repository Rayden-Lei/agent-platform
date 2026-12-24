import { useRef, useState } from 'react'
import { toast } from "sonner"
import type { ChatAttachment, ChatDone, ChatPayload, ChatTransport } from '../../api'
import type { Msg } from './types'

// 对话发送的状态机：追加占位消息 → SSE 流式 patch 最后一条 assistant → 结束后回传会话 id；支持停止、重新生成与编辑重答。
// 发送函数由页面注入（transport）：登录对话、装配页调试、分享访客共用这一套状态机，本身不绑定任何接口；没有 transport 时不发送
interface Options {
  transport?: ChatTransport
  conversationId: number | null
  onConversationCreated: (id: number) => void
  /** 正常答完一轮：回答已落库，页面据此去取追问建议、新标题（docs/15 CH-16、CH-20） */
  onAnswered?: (evt: ChatDone) => void
}

// 一次发送的三种形态（docs/15 CH-06）：普通发送；重新生成最后一轮（服务端不新增问题、旧回答打失效标记）；
// 编辑某个问题后重答（服务端把它和之后的消息打失效标记、落一条新问题）
type SendMode = { kind: 'send'; attachments?: ChatAttachment[] } | { kind: 'regenerate' } | { kind: 'edit'; messageId: number }

export function useChatStream(messages: Msg[], setMessages: React.Dispatch<React.SetStateAction<Msg[]>>, { transport, conversationId, onConversationCreated, onAnswered }: Options) {
  const [sending, setSending] = useState(false)
  // 当前流式请求的 AbortController："停止"按钮通过它中断整个 SSE 流
  const abortRef = useRef<AbortController | null>(null)

  // 更新流式过程中最后一条 assistant 消息（浅拷贝后原地修改，保持不可变更新语义）
  const patchLast = (fn: (last: Msg) => void) => {
    setMessages((prev) => {
      if (prev.length === 0) return prev
      const next = [...prev]
      const last = { ...next[next.length - 1] }
      fn(last)
      next[next.length - 1] = last
      return next
    })
  }

  // 给这一轮的问题（倒数第二条）补上服务端 id：响应头、done、error 都可能带。有了 id 才能就地编辑这句
  const setQuestionId = (id?: number | null) => {
    if (!id) return
    setMessages((prev) => {
      const i = prev.length - 2
      if (i < 0 || prev[i].role !== 'user' || prev[i].id === id) return prev
      const next = [...prev]
      next[i] = { ...next[i], id }
      return next
    })
  }

  const doSend = async (text: string, mode: SendMode) => {
    if (!text || !transport || sending) return
    // 建流前就被拒的重新生成 / 编辑：服务端什么都没改，界面要还原成发送前的样子
    const before = messages
    const createdAt = new Date().toISOString()
    if (mode.kind === 'regenerate') {
      // 弹掉最后一条回答（失败、停止的也是一条回答），补一条新的空占位。
      // 只在最后一条确实是回答时才弹：最后一条是问题时弹掉它会让问题从界面上消失
      setMessages((prev) => {
        const next = [...prev]
        if (next[next.length - 1]?.role === 'assistant') next.pop()
        next.push({ role: 'assistant', content: '' })
        return next
      })
    } else if (mode.kind === 'edit') {
      // 线性失效（D-23）：被编辑的问题和它之后的消息都不再显示，换成新问题 + 空占位
      setMessages((prev) => {
        const idx = prev.findIndex((m) => m.role === 'user' && m.id === mode.messageId)
        // 改的是问法，原问题带的文件沿用（服务端同样会带到新问题上）
        return idx < 0 ? prev : [...prev.slice(0, idx), { role: 'user', content: text, attachments: prev[idx].attachments, createdAt }, { role: 'assistant', content: '' }]
      })
    } else {
      setMessages((prev) => [...prev, { role: 'user', content: text, attachments: mode.attachments, createdAt }, { role: 'assistant', content: '' }])
    }
    setSending(true)
    const controller = new AbortController()
    abortRef.current = controller
    // 响应头里的会话 id：中途停止 / 断流时收不到 done，靠它把首轮新建的会话交给页面
    let startedCid: number | null = null
    const handOverConversation = (cid: number | null) => { if (cid && cid !== conversationId) onConversationCreated(cid) }
    const payload: ChatPayload = {
      message: text, conversation_id: conversationId,
      ...(mode.kind === 'regenerate' ? { regenerate: true } : {}),
      ...(mode.kind === 'edit' ? { edit_message_id: mode.messageId } : {}),
      ...(mode.kind === 'send' && mode.attachments?.length ? { attachment_ids: mode.attachments.map((a) => a.id) } : {}),
    }
    try {
      const newCid = await transport(payload, {
        onStart: (evt) => { startedCid = evt.conversation_id; setQuestionId(evt.user_message_id) },
        onCitations: (citations, kbUnsearchable) => patchLast((last) => { last.citations = citations; last.kbUnsearchable = kbUnsearchable }),
        onDelta: (content) => patchLast((last) => { last.content += content }),
        // 推理内容是独立的流，进来时正文通常还没开始；接住它才能在"思考过程"里展示真实思维链
        onReasoning: (content) => patchLast((last) => { last.reasoning = (last.reasoning || '') + content }),
        onToolCall: (tc) => patchLast((last) => {
          last.tools = [...(last.tools || []), { id: tc.id, name: tc.name || '工具', args: tc.arguments ?? {}, status: 'running' as const }]
        }),
        // 工具结果返回：优先按 tool_call_id 精确匹配，匹配不到回退到第一条仍 running 的步骤
        onToolResult: (tr) => patchLast((last) => {
          const tools = last.tools || []
          let idx = tools.findIndex((t) => t.id && tr.tool_call_id && t.id === tr.tool_call_id)
          if (idx < 0) idx = tools.findIndex((t) => t.status === 'running')
          if (idx >= 0) {
            const next = tools.slice()
            next[idx] = { ...next[idx], status: 'done' as const, result: tr.content }
            last.tools = next
          }
        }),
        // 以错误结束（docs/15 CH-06）：服务端已落一条 failed 回答（正文是出错前的部分），这里同样只标状态与原因，
        // 不再往正文里拼"[错误] …"——那会让复制、朗读、调试历史都带上一句报错
        onError: (errMsg, evt) => {
          patchLast((last) => {
            // 被别人取消的与自己点停止一样显示"已停止"，不当成出错
            if (evt.interrupted) last.status = 'cancelled'
            else { last.status = 'failed'; last.error = errMsg }
            last.createdAt = new Date().toISOString()
            if (evt.message_id) last.id = evt.message_id
          })
          setQuestionId(evt.user_message_id)
        },
        // 仅调试：实际系统提示词与调用链步骤挂在这条回答上，"详情"里看
        onPrompt: (prompt) => patchLast((last) => { last.prompt = prompt }),
        onTrace: (step) => patchLast((last) => { last.trace = [...(last.trace || []), step] }),
        // 流结束：附带 token 用量、运行记录 id（可跳详情）与回答、问题的消息 id；调试另带耗时与成本
        onDone: (evt) => {
          patchLast((last) => {
            if (evt.usage) last.usage = evt.usage
            last.runId = evt.run_id; last.id = evt.message_id; last.metrics = evt.metrics; last.createdAt = new Date().toISOString()
            last.status = 'complete'
            last.byFallback = evt.fallback_from_model_id != null
          })
          setQuestionId(evt.user_message_id)
          onAnswered?.(evt)
        },
      }, controller.signal)
      handOverConversation(newCid)
    } catch (e) {
      if ((e as { name?: string }).name === 'AbortError') {
        // 主动停止：服务端按 cancelled 落库（正文是停止前的部分，一个字没有也落），本地同样标成已停止
        patchLast((last) => {
          if (last.role !== 'assistant' || last.status) return
          last.status = 'cancelled'
          last.createdAt = new Date().toISOString() // 脚注靠时间这一栏挂"已停止"标记
        })
        handOverConversation(startedCid)
        return
      }
      const text = (e as Error).message || '发送失败'
      toast.error(text)
      if (startedCid == null && mode.kind !== 'send') {
        // 重新生成 / 编辑在建流前被拒（会话正忙、内容已过期等 409）：服务端没动，界面还原
        setMessages(before)
      } else {
        // 普通发送被拒，或流读到一半断了：占位回答标成失败、写上原因，可就地重试
        patchLast((last) => { if (last.role === 'assistant') { last.status = 'failed'; last.error = text } })
        handOverConversation(startedCid)
      }
    } finally {
      setSending(false)
      abortRef.current = null
    }
  }

  const stop = () => abortRef.current?.abort()
  const regenerate = () => {
    const userIdx = messages.map((m) => m.role).lastIndexOf('user')
    if (userIdx < 0) return
    const question = messages[userIdx]
    // 这一问从没落库（建流前就被拒，或者还没有会话）：服务端没有可重答的东西，去掉本地这一问一答，按一次新的发送重来
    if (question.id == null || conversationId == null) {
      if (sending || !transport) return
      setMessages((prev) => prev.slice(0, userIdx))
      void doSend(question.content, { kind: 'send', attachments: question.attachments })
      return
    }
    void doSend(question.content, { kind: 'regenerate' })
  }
  // 编辑某个已落库的问题后重答：没有会话或这条消息不在当前列表里（已被别处替换）就不发
  const edit = (messageId: number, text: string) => {
    const trimmed = text.trim()
    if (!trimmed || conversationId == null || !messages.some((m) => m.role === 'user' && m.id === messageId)) return
    void doSend(trimmed, { kind: 'edit', messageId })
  }
  return { sending, send: (text: string, attachments?: ChatAttachment[]) => doSend(text, { kind: 'send', attachments }), stop, regenerate, edit }
}
