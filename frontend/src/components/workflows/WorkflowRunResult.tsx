import { Link } from 'react-router-dom'
import type { WorkflowRunResult as RunResult } from '../../api'
import Badge from '../ui/Badge'
import JsonView from '../common/JsonView'
import Notice from '../common/Notice'

// 工作流一次运行的结果：成功 / 待审核 / 失败三种状态，成功给输出、待审核给中断信息，
// 并统一给出运行记录入口（节点日志、耗时与 token 在详情页）。
// 手动运行弹窗与工作流运行页共用，避免两处各写一套状态文案。
export default function WorkflowRunResult({ result }: { result: RunResult }) {
  const link = result.run_id && <Link to={`/runs/${result.run_id}`} className="text-[12.5px] leading-[22px] text-primary hover:underline">运行 #{result.run_id}</Link>
  return (
    <div className="flex flex-col gap-2.5">
      {result.status === 'success' && <Notice tone="success" title="运行成功" action={link} />}
      {result.status === 'awaiting_review' && <Notice title="等待人工审核" action={link}>流程停在人工审核节点，到运行记录里通过或拒绝后继续。</Notice>}
      {result.status !== 'success' && result.status !== 'awaiting_review' && <Notice tone="error" title="运行失败" action={link}>{result.error}</Notice>}

      {result.status === 'success' && <JsonView title="输出" value={result.output} maxHeight={200} />}
      {result.status === 'awaiting_review' && <JsonView title="中断信息" value={result.interrupt} maxHeight={160} />}
      {result.steps?.length > 0 && (
        <div className="flex flex-wrap gap-1">
          {result.steps.map((s, i) => <Badge key={i} tone="neutral">{s}</Badge>)}
        </div>
      )}
    </div>
  )
}
