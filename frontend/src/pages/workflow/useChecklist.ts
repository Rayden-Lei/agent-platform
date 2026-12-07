import { useCallback, useEffect, useRef, useState } from 'react'
import { validateWorkflow, type WorkflowGraph, type WorkflowIssue } from '../../api'
import { errorText } from '../../utils/errors'

// 图变化后多久发起校验：太短会把每次拖动都变成一个请求，太长反馈迟钝（与 CronField 的预览同一口径）
export const CHECKLIST_DEBOUNCE_MS = 800

export interface ChecklistState {
  errors: WorkflowIssue[]
  warnings: WorkflowIssue[]
  /** 校验请求本身的失败（网络 / 登录过期）：如实显示，不假装"没问题" */
  error: string | null
  loading: boolean
}

// 检查清单：图变化后防抖调 /workflows/validate，只认最后一次请求的结果（请求序号），
// 编辑器顶栏的徽标与面板都用它。防抖与竞态的处理照 components/admin/CronField.tsx。
export function useChecklist(graph: WorkflowGraph | null) {
  const [state, setState] = useState<ChecklistState>({ errors: [], warnings: [], error: null, loading: false })
  const seq = useRef(0)
  // 手动刷新（点开面板 / 点发布时）：与图变化走同一条路径，保证拿到的是当下的结果
  const [refreshKey, setRefreshKey] = useState(0)
  // 画布每次变化都是新对象，用 JSON 串当依赖：只有内容真的变了才重新校验。
  // 只取校验会读的部分（节点 id / type / config 与连线）：拖动节点只改 position，不该触发一次校验
  const graphKey = graph
    ? JSON.stringify({ nodes: graph.nodes.map((n) => [n.id, n.type, n.config]), edges: graph.edges })
    : ''
  // 最近一次成功的结果：校验请求失败时保留它（徽标不归零、发布前不误以为"没问题"），同时如实显示失败原因
  const lastOk = useRef<{ errors: WorkflowIssue[]; warnings: WorkflowIssue[] }>({ errors: [], warnings: [] })
  // 发请求时取最新的图：run 不依赖 graph 对象本身（拖动节点也会换新对象），否则 graphKey 去掉 position 也白去
  const graphRef = useRef(graph)
  useEffect(() => { graphRef.current = graph })

  // 真正发请求的地方：校验失败不影响保存（保存只拦结构错误，后端自己会拦），
  // 但要让用户知道清单不可信 —— 面板上如实显示失败原因。
  const run = useCallback(async (mine: number) => {
    const current = graphRef.current
    if (!current) return null
    try {
      const res = await validateWorkflow(current)
      if (seq.current !== mine) return null
      const next = { errors: res.errors || [], warnings: res.warnings || [], error: null as string | null, loading: false }
      lastOk.current = { errors: next.errors, warnings: next.warnings }
      setState(next)
      return next
    } catch (e) {
      if (seq.current !== mine) return null
      const next = { ...lastOk.current, error: errorText(e, '检查清单获取失败'), loading: false }
      setState(next)
      return next
    }
  }, [])

  useEffect(() => {
    const mine = ++seq.current
    if (!graph) { setState({ errors: [], warnings: [], error: null, loading: false }); return }
    const timer = setTimeout(() => {
      setState((prev) => ({ ...prev, loading: true }))
      void run(mine)
    }, CHECKLIST_DEBOUNCE_MS)
    return () => clearTimeout(timer)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [graphKey, refreshKey, run])

  // 立刻重新校验一次（不等防抖）：点开面板、点发布时用，避免拿 800ms 前的旧结果做判断
  const refresh = useCallback(() => setRefreshKey((k) => k + 1), [])

  // 同步校验并等结果：发布前用它判断"此刻"这张图有没有问题
  const validateNow = useCallback(async () => {
    const mine = ++seq.current
    setState((prev) => ({ ...prev, loading: true }))
    const res = await run(mine)
    return res ?? { errors: [], warnings: [], error: null, loading: false }
  }, [run])

  return { ...state, errorCount: state.errors.length, warningCount: state.warnings.length, refresh, validateNow }
}
