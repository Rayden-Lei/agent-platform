import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { toast } from 'sonner'
import { cancelRun, getRun, resumeTestRun, startTestRun, type RunDetail, type WorkflowGraph } from '../../../api'
import { errorText } from '../../../utils/errors'
import { nodeOutputs, runOverlay, type RunOverlay } from './nodeStates'

// 编辑器里正在看的那次运行（docs/15 WF-07）：发起试运行后逐次查询，节点一个个亮起来；也可以打开以前的一次叠加到画布上看。
const POLL_MS = 600
const RETRY_MS = 3000

export function useDebugRun(workflowId: number | null) {
  const [inputs, setInputs] = useState<Record<string, unknown>>({}) // 按开始节点的声明填的入参
  const [run, setRun] = useState<RunDetail | null>(null)
  const [nodeIds, setNodeIds] = useState<string[]>([]) // 发起或打开这次运行时画布上有哪些节点
  const [busy, setBusy] = useState(false) // 发起 / 停止 / 审批的请求还没回来
  const wanted = useRef<number | null>(null) // 现在要看的是哪一次：连着点几条历史时，先发的后到不能盖掉后点的

  const show = useCallback(async (runId: number) => {
    wanted.current = runId
    const next = await getRun(runId)
    if (wanted.current === runId) setRun(next)
  }, [])

  // 每拿到一次结果再排下一次，上一次没回来不会叠着发；页面不可见时不查
  useEffect(() => {
    if (run?.status !== 'running') return
    const id = run.id
    let timer = 0
    const tick = () => {
      if (document.visibilityState !== 'visible') { timer = window.setTimeout(tick, RETRY_MS); return }
      show(id).catch(() => { timer = window.setTimeout(tick, RETRY_MS) }) // 偶发失败就过一会儿再查，运行本身不受影响
    }
    timer = window.setTimeout(tick, POLL_MS)
    return () => window.clearTimeout(timer)
  }, [run, show])

  const guarded = async (action: () => Promise<unknown>, failed: string): Promise<boolean> => {
    setBusy(true)
    try {
      await action()
      return true
    } catch (e) {
      toast.error(errorText(e, failed))
      return false
    } finally {
      setBusy(false)
    }
  }

  const start = (graph: WorkflowGraph) => guarded(async () => {
    // 空串按未填处理（后端对必填缺值给 400，文案更准确，前端不重复校验）
    const filled = Object.fromEntries(Object.entries(inputs).filter(([, v]) => v !== undefined && v !== ''))
    const { run_id } = await startTestRun({ graph, inputs: filled, workflow_id: workflowId })
    setNodeIds(graph.nodes.map((n) => n.id))
    await show(run_id)
  }, '试运行没有发起成功')

  // 停止后引擎在下一个节点开始前停下；刚好已经跑完时后端 409，刷新一下看到的就是结果
  const stop = () => run && guarded(async () => { try { await cancelRun(run.id) } finally { await show(run.id) } }, '停止失败')
  const review = (decision: 'approved' | 'rejected', comment: string) => run
    ? guarded(async () => { await resumeTestRun(run.id, { decision, ...(comment.trim() ? { comment: comment.trim() } : {}) }); await show(run.id) }, '提交审批失败')
    : Promise.resolve(false)
  const open = (runId: number, canvasIds: string[]) => guarded(() => { setNodeIds(canvasIds); return show(runId) }, '打开这次运行失败')
  const clear = () => { wanted.current = null; setRun(null) }

  const overlay = useMemo<RunOverlay | null>(() => (run ? runOverlay(run, nodeIds) : null), [run, nodeIds])
  const outputs = useMemo(() => nodeOutputs(run?.nodes ?? []), [run])
  return { workflowId, inputs, setInputs, run, busy, running: run?.status === 'running', overlay, outputs, start, stop, review, open, clear }
}

export type DebugRun = ReturnType<typeof useDebugRun>
