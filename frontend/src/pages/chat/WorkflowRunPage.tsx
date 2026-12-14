import { useEffect, useState } from 'react'
import { History, Play, Workflow } from 'lucide-react'
import { Link, useParams } from 'react-router-dom'
import { toast } from 'sonner'
import {
  getWorkflow, getWorkflowParameters, listRuns, runWorkflow,
  type WorkflowRunResult as RunResult,
} from '../../api'
import { useAsyncData } from '../../hooks/useAsyncData'
import { useIsMobile } from '../../hooks/useIsMobile'
import ChatWorkspace, { ChatSidebarBody } from '../../components/chat/ChatWorkspace'
import Button from '../../components/ui/Button'
import StatusTag from '../../components/common/StatusTag'
import ErrorState from '../../components/common/ErrorState'
import VariableFormFields from '../../components/workflows/VariableFormFields'
import WorkflowRunResultPanel from '../../components/workflows/WorkflowRunResult'
import { errorText } from '../../utils/errors'
import { fromNow } from '../../utils/time'

// 工作流运行页：左侧是这台工作流的运行历史，右侧是参数表单 + 运行结果。
// 工作流是"确定性流程"，不该被做成聊天：开始节点声明的每个变量都按类型生成输入项，运行是同步的，结果直接展示。
// 单文本变量的工作流天然退化成一个输入框 + 运行按钮，与过去的"一句话触发"体验一致。
export default function WorkflowRunPage() {
  const { id } = useParams()
  const wfId = Number(id)
  const isMobile = useIsMobile()
  const [showList, setShowList] = useState(false)

  const { data: wf, loading, error, reload } = useAsyncData(() => getWorkflow(wfId), [wfId], { errorText: '加载工作流失败' })
  const { data: params, error: paramsError, reload: reloadParams } = useAsyncData(
    () => getWorkflowParameters(wfId), [wfId], { errorText: '读取输入声明失败' },
  )
  const runs = useAsyncData(() => listRuns({ workflow_id: wfId, page: 1, page_size: 30 }), [wfId], { errorText: '加载运行记录失败' })

  const [values, setValues] = useState<Record<string, unknown>>({})
  const [running, setRunning] = useState(false)
  const [result, setResult] = useState<RunResult | null>(null)

  // 声明里的默认值先填上：必填项用户只需要改该改的，可选参数不用一个个手填
  useEffect(() => {
    if (!params) return
    const defaults: Record<string, unknown> = {}
    params.variables.forEach((v) => { if (v.default != null) defaults[v.name] = v.default })
    setValues(defaults)
  }, [params])

  const published = !!wf?.published_version && !!wf.node_count
  const canRun = published && !running && !paramsError

  const run = async () => {
    if (!wf || !canRun) return
    setRunning(true)
    setResult(null)
    try {
      // 空串按未填处理：后端对必填缺值返回 400，文案足够清楚，前端不再重复一套校验
      const inputs: Record<string, unknown> = {}
      Object.entries(values).forEach(([k, v]) => { if (v !== undefined && v !== '') inputs[k] = v })
      const r = await runWorkflow(wf.id, { inputs })
      setResult(r)
      runs.reload()
      reload()
    } catch (e) {
      toast.error(errorText(e, '运行失败'))
    } finally {
      setRunning(false)
    }
  }

  const history = runs.data?.items ?? []

  const sidebar = (
    <ChatSidebarBody isMobile={isMobile}>
      <div className="flex shrink-0 items-center justify-between px-1">
        <span className="text-[12.5px] font-semibold" style={{ color: 'var(--fg)' }}>运行历史</span>
        <Link to={`/runs?workflow_id=${wfId}`} className="text-[11.5px] hover:underline" style={{ color: 'var(--accent)' }}>全部</Link>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto">
        {runs.error ? (
          <ErrorState compact message={runs.error} onRetry={() => runs.reload()} />
        ) : runs.loading && history.length === 0 ? (
          <div className="py-6 text-center text-[12.5px]" style={{ color: 'var(--fg-subtle)' }}>加载中…</div>
        ) : history.length === 0 ? (
          <div className="px-2 py-6 text-center text-[12.5px] leading-relaxed" style={{ color: 'var(--fg-subtle)' }}>
            还没有运行记录<br />右侧填好参数点「运行」开始第一次
          </div>
        ) : (
          history.map((r) => (
            <Link
              key={r.id}
              to={`/runs/${r.id}`}
              className="conv-item flex flex-col gap-1 rounded-[10px] px-2.5 py-2"
            >
              <span className="flex items-center gap-1.5">
                <StatusTag domain="run" value={r.status} />
                <span className="ml-auto text-[11px]" style={{ color: 'var(--fg-subtle)' }}>{fromNow(r.started_at || r.finished_at)}</span>
              </span>
              <span className="flex items-center gap-1.5 text-[11.5px]" style={{ color: 'var(--fg-muted)' }}>
                <span className="tabular-nums">#{r.id}</span>
                <span aria-hidden="true" style={{ opacity: 0.6 }}>·</span>
                <span>{Math.round((r.latency_ms || 0) / 100) / 10}s</span>
              </span>
            </Link>
          ))
        )}
      </div>
    </ChatSidebarBody>
  )

  const header = (
    <div className="flex w-full items-center gap-3">
      <span
        className="flex size-9 shrink-0 items-center justify-center rounded-[11px]"
        style={{ background: 'var(--accent)', color: 'var(--accent-fg)' }}
        aria-hidden="true"
      >
        <Workflow className="size-4" />
      </span>
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2">
          <span className="truncate text-[15px] font-semibold" style={{ color: 'var(--fg)' }}>{wf?.name ?? '加载中…'}</span>
          <span className="shrink-0 rounded-full px-2 py-0.5 text-[10.5px]" style={{ background: 'var(--accent-soft)', color: 'var(--accent)' }}>工作流</span>
        </div>
        <div className="mt-0.5 truncate text-[12px]" style={{ color: 'var(--fg-muted)' }}>
          {wf?.description || '按开始节点的变量声明填参数，运行一次'}
        </div>
      </div>
      {isMobile && (
        <Button size="sm" variant="secondary" icon={<History />} onClick={() => setShowList(true)}>历史</Button>
      )}
    </div>
  )

  const main = (
    <div className="flex min-h-0 flex-1 flex-col">
      {header && (
        <div className="flex shrink-0 items-center gap-2 px-4 sm:px-5" style={{ height: 56, background: 'var(--bg-elev)', borderBottom: '1px solid var(--border)' }}>
          {header}
        </div>
      )}
      <div className="min-h-0 flex-1 overflow-auto">
        <div className="mx-auto w-full px-5 py-6" style={{ maxWidth: 680 }}>
          {error ? (
            <ErrorState message={error} onRetry={() => reload()} />
          ) : loading && !wf ? (
            <div className="text-[13px]" style={{ color: 'var(--fg-muted)' }}>正在加载工作流…</div>
          ) : (
            <>
              {!published && (
                <div className="mb-4 rounded-xl px-3.5 py-2.5 text-[12.5px] leading-relaxed" style={{ background: 'var(--warning-soft)', color: 'var(--warning)' }}>
                  这个工作流还没发布（或还没有节点），暂时不能运行。先回到详情页发布一版。
                </div>
              )}

              <div className="rounded-2xl p-5" style={{ background: 'var(--bg-soft-2)', border: '1px solid var(--border)' }}>
                <div className="mb-3 flex items-center justify-between">
                  <span className="text-[13px] font-semibold" style={{ color: 'var(--fg)' }}>运行参数</span>
                  {paramsError && (
                    <button type="button" onClick={() => reloadParams()} className="text-[12px] underline" style={{ color: 'var(--danger)' }}>重试读取</button>
                  )}
                </div>
                {paramsError ? (
                  <p className="m-0 text-[12.5px]" style={{ color: 'var(--danger)' }}>{paramsError}</p>
                ) : !params ? (
                  <p className="m-0 text-[12.5px]" style={{ color: 'var(--fg-subtle)' }}>正在读取输入声明…</p>
                ) : (
                  <VariableFormFields variables={params.variables} values={values} onChange={setValues} disabled={running} idPrefix="wf-run-page" />
                )}

                <div className="mt-4 flex items-center justify-between gap-3">
                  <span className="text-[11.5px]" style={{ color: 'var(--fg-subtle)' }}>运行同步等待结束，长流程到运行记录页跟踪</span>
                  <Button variant="primary" size="md" icon={<Play />} disabled={!canRun} onClick={() => void run()}>
                    {running ? '运行中…' : '运行'}
                  </Button>
                </div>
              </div>

              {result && (
                <div className="mt-4">
                  <WorkflowRunResultPanel result={result} />
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  )

  return <ChatWorkspace sidebar={sidebar} isMobile={isMobile} showList={showList}>{main}</ChatWorkspace>
}
