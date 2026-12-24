import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { Citation, KbUnsearchable, ToolStep } from './types'

// 思考过程：折叠成一行，进行中显示呼吸脉冲与实时计时；点开看模型的实际推理与步骤。
//
// 数据来源：后端 reasoning 事件（模型的 reasoning_content / thinking），逐 token 累积成整段。
// 不是所有模型都给推理内容——没有时展开区只列步骤（检索命中数、工具调用），
// 摘要行也相应改成"调用了 N 个工具"，不假称"思考"。
interface Props {
  citations?: Citation[]
  // 本轮检索不了的库（向量模型被停用/删除）。有值时在摘要行直接点名，不让它安静地消失
  kbUnsearchable?: KbUnsearchable[]
  tools?: ToolStep[]
  reasoning?: string
  // 思考阶段：正文还没开始（streaming && 没有正文）。计时器按它跑
  running?: boolean
  // 整轮是否还在进行（含正文生成阶段）。用来区分"思考完了"与"整轮结束"
  streaming?: boolean
}

const CHEVRON = (
  <svg width="9" height="9" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round">
    <path d="M6 9l6 6 6-6" />
  </svg>
)

export default function ThinkingTrace({ citations, kbUnsearchable, tools, reasoning, running, streaming = false }: Props) {
  const [open, setOpen] = useState(false)
  const [elapsed, setElapsed] = useState(0)
  const startRef = useRef<number>(0)
  const doneMsRef = useRef<number | null>(null)
  // 思维链是限高滚动的：新 token 进来时必须跟着滚到底，否则读者看到的永远是开头那几句
  const reasonRef = useRef<HTMLDivElement>(null)

  const hasCitations = Array.isArray(citations) && citations.length > 0
  const brokenKbs = Array.isArray(kbUnsearchable) ? kbUnsearchable : []
  const hasTools = Array.isArray(tools) && tools.length > 0
  const hasReasoning = !!reasoning && reasoning.length > 0
  const toolCount = tools?.length ?? 0

  // 计时：进行中每 100ms 刷新；结束后把总时长固化下来，摘要行显示"N.N 秒"。
  //
  // startRef 只在**本次回答的计时还没开始过**时初始化，不随 running 翻转而重置：
  // running 的实际取值是 `streaming && !hasContent`，正文一开始输出就变 false；
  // 若中途正文又清空（工具调用后重新生成），它会再变回 true。按 running 重置的话
  // 起点被反复推后，计时永远从头算，界面看起来像"卡在思考"。
  useEffect(() => {
    if (running) {
      if (startRef.current === 0) startRef.current = Date.now()
      const t = window.setInterval(() => setElapsed((Date.now() - startRef.current) / 1000), 100)
      return () => { window.clearInterval(t) }
    }
    // 计时停下的这一刻把总时长固化：只记第一次，后续再变也不覆盖（避免"思考了 3 秒"被改小）
    if (doneMsRef.current === null && startRef.current) {
      doneMsRef.current = Date.now() - startRef.current
    }
  }, [running])

  // 推理内容增长时钉到底部（流式期间才有意义，结束后保留当前位置让用户自己看）
  //
  // 必须放在下面的提前 return **之前**：hook 的调用顺序在组件的每次渲染里必须完全一致。
  // 曾经它写在 return 之后，于是「还没有任何过程信息」时首次渲染少调一个 hook，
  // 模型开始输出（citations / reasoning 到达）后的那次渲染多调一个 —— React 直接抛
  // "Rendered fewer hooks than expected"，整棵应用树被卸载，页面在模型出字的那一刻变白。
  useLayoutEffect(() => {
    const el = reasonRef.current
    if (el && running) el.scrollTop = el.scrollHeight
  }, [reasoning, running])

  // 三者都没有：不渲染这一行（以下不许再出现任何 hook）
  if (!hasReasoning && !hasCitations && !hasTools && !brokenKbs.length && !running) return null

  // 摘要：有推理内容才说"思考了 N 秒"，否则只说做了什么。
  // 历史回放（从库里读出的旧消息）没有真实计时，doneMsRef 与 elapsed 都是 0，
  // 那时不能显示"思考了 0.0 秒"——那个数字是假的，改成只说"思考过程"。
  //
  // running 只表示"思考阶段"（正文还没开始）。思考完了、正文还在往外吐的那段时间
  // running 已经是 false，摘要要能反映"还在生成"，否则用户看到秒数停住、正文在动，
  // 会以为是卡了。
  const timedMs = doneMsRef.current ?? (elapsed > 0 ? elapsed * 1000 : null)
  const generating = !running && streaming
  const summary = hasReasoning
    ? (running
        ? '正在思考'
        : generating
          ? (timedMs === null ? '正在生成回答' : `思考了 ${(timedMs / 1000).toFixed(1)} 秒，正在生成回答`)
          : timedMs === null ? '思考过程' : `思考了 ${(timedMs / 1000).toFixed(1)} 秒`)
    : [
        hasCitations ? `检索 ${citations!.length} 条` : '',
        toolCount ? `调用 ${toolCount} 个工具` : '',
        brokenKbs.length ? `${brokenKbs.length} 个知识库无法检索` : '',
      ].filter(Boolean).join(' · ') || '已处理'

  // 有推理内容时默认展开，让用户看到模型在想什么；纯步骤则默认收起
  const expanded = open || (hasReasoning && running)

  return (
    <div className="self-start max-w-full">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={expanded}
        className="flex items-center gap-[7px] text-[12.5px] select-none"
        style={{ color: running ? 'var(--fg)' : 'var(--fg-muted)' }}
      >
        <span
          className="w-1.5 h-1.5 rounded-full shrink-0"
          style={{
            background: running ? 'var(--accent)' : 'var(--fg-subtle)',
            animation: running ? 'breathe 1.6s ease-in-out infinite' : 'none',
          }}
        />
        <span>{summary}</span>
        {running && hasReasoning && (
          <span className="text-[11px]" style={{ color: 'var(--fg-subtle)', fontVariantNumeric: 'tabular-nums' }}>
            {elapsed.toFixed(1)}s
          </span>
        )}
        <span className="flex items-center" style={{ color: 'var(--fg-subtle)', transform: expanded ? 'rotate(180deg)' : 'none', transition: 'transform .18s' }}>
          {CHEVRON}
        </span>
      </button>

      {expanded && (
        <div
          className="mt-[7px] ml-0.5 pl-3 text-[12.5px] leading-[1.75]"
          style={{ borderLeft: '1px solid var(--border)', color: 'var(--fg-muted)' }}
        >
          {/* 模型的真实推理：斜体 + 更淡的颜色，和回答正文区分开。
              限高 200px 内部滚动：思维链经常上千字，不限高会把整条回答顶到屏幕外（2026-11-05 反馈）。
              滚动条与全站一致（细滚动条），滚到底能看到末尾，不会被截断。 */}
          {hasReasoning && (
            <div
              ref={reasonRef}
              className="whitespace-pre-wrap italic mb-1.5 overflow-y-auto"
              style={{ color: 'var(--fg-muted)', maxHeight: 200 }}
            >
              {reasoning}
            </div>
          )}
          {hasCitations && (
            <div className="flex items-center gap-1.5">
              <span style={{ color: 'var(--accent)' }}>检索知识库</span>
              <span>命中 {citations!.length} 条相关片段</span>
            </div>
          )}
          {/* 库坏了要看得见：回答里没有引用时，用户必须能区分"库里确实没内容"与"库当前检索不了"。
              只追加这一块，不改动引用卡片的既有展示。 */}
          {brokenKbs.map((kb) => (
            <div key={kb.kb_id} className="flex flex-wrap items-baseline gap-x-1.5" style={{ color: 'var(--warning)' }}>
              <span>知识库「{kb.kb_name}」当前无法检索</span>
              <span className="text-[11.5px]" style={{ color: 'var(--fg-subtle)' }}>{kb.reason}</span>
            </div>
          ))}
          {/* 工具调用不再在这里列：下方 ToolList 已经一行一个完整渲染（名称 + 入参 + 可展开的结果），
              这里再列一遍就是 2026-11-05 使用者指出的"calculator 出现两次"。摘要行仍保留"调用 N 个工具"。 */}
        </div>
      )}
    </div>
  )
}
