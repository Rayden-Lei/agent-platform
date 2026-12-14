import { CircleCheck, CircleX, TriangleAlert } from 'lucide-react'
import { Link } from 'react-router-dom'
import type { WorkflowRunResult as RunResult } from '../../api'
import Badge from '../ui/Badge'
import JsonView from '../common/JsonView'

// 工作流一次运行的结果：成功 / 待审核 / 失败三种状态，成功给输出、待审核给中断信息，
// 并统一给出运行记录入口（节点日志、耗时与 token 在详情页）。
// 手动运行弹窗与工作流运行页共用，避免两处各写一套状态文案。
export default function WorkflowRunResult({ result }: { result: RunResult }) {
  return (
    <div className="flex flex-col gap-2.5">
      {result.status === 'success' && (
        <div className="flex items-center gap-2 rounded-lg border border-[rgba(22,163,74,.35)] bg-[rgba(22,163,74,.10)] px-3 py-2">
          <CircleCheck className="size-3.5 text-[#15803D]" />
          <span className="text-[13px]">运行成功</span>
        </div>
      )}
      {result.status === 'awaiting_review' && (
        <div className="flex items-start gap-2 rounded-lg border border-[rgba(217,119,6,.35)] bg-[rgba(217,119,6,.10)] px-3 py-2">
          <TriangleAlert className="mt-0.5 size-3.5 shrink-0 text-[#B45309]" />
          <div className="text-[13px]">
            <div>等待人工审核</div>
            <div className="text-muted-foreground">流程停在人工审核节点，到运行记录里通过或驳回后继续。</div>
          </div>
        </div>
      )}
      {result.status !== 'success' && result.status !== 'awaiting_review' && (
        <div className="flex items-start gap-2 rounded-lg border border-destructive/30 bg-destructive/5 px-3 py-2">
          <CircleX className="mt-0.5 size-3.5 shrink-0 text-destructive" />
          <div className="min-w-0 text-[13px]">
            <div className="text-destructive">运行失败</div>
            {result.error && <div className="break-words text-muted-foreground">{result.error}</div>}
          </div>
        </div>
      )}

      {result.run_id && (
        <div className="text-[13px]">
          运行记录：<Link to={`/runs/${result.run_id}`} className="text-primary hover:underline">#{result.run_id}</Link>
          <span className="text-muted-foreground">（节点日志、耗时与 token 在详情页）</span>
        </div>
      )}
      {result.status === 'success' && <JsonView value={result.output} maxHeight={200} />}
      {result.status === 'awaiting_review' && <JsonView value={result.interrupt} maxHeight={160} />}
      {result.steps?.length > 0 && (
        <div className="flex flex-wrap gap-1">
          {result.steps.map((s, i) => <Badge key={i} tone="neutral">{s}</Badge>)}
        </div>
      )}
    </div>
  )
}
