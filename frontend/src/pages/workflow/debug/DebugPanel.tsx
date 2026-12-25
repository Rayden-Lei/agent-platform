import { useMemo } from 'react'
import { Play, Square, X } from 'lucide-react'
import { Link } from 'react-router-dom'
import type { ToolParameters } from '../../../api'
import JsonView from '../../../components/common/JsonView'
import Notice from '../../../components/common/Notice'
import Button from '../../../components/ui/Button'
import VariableFormFields from '../../../components/workflows/VariableFormFields'
import { formatNumber } from '../../../utils/format'
import { formatDuration } from '../../../utils/time'
import { startVariablesOf, type FlowNodeType } from '../palette'
import NodeRunList from './NodeRunList'
import ReviewBox from './ReviewBox'
import RunHistory from './RunHistory'
import SingleNodeRun, { SINGLE_RUN_TYPES } from './SingleNodeRun'
import type { DebugRun } from './useDebugRun'

// 编辑器右侧的「调试」页签（docs/15 WF-07）：填入参试运行当前画布（不用先保存）→ 逐节点看结果 → 在审核节点上直接审批；
// 选中画布上的节点可以单独运行它；下面是这个工作流最近的运行，点开叠加到画布上看。
interface Props {
  debug: DebugRun
  onStart: () => void
  selected: FlowNodeType | undefined
  nodes: FlowNodeType[]
  toolParams?: ToolParameters
  onSelectNode: (nodeId: string) => void
}

const SECTION = 'flex flex-col gap-2 border-t border-border pt-4'

function RunResult({ debug, selected, onSelectNode }: Pick<Props, 'debug' | 'onSelectNode'> & { selected: string | undefined }) {
  const { run } = debug
  if (!run) return null
  const tokens = run.token_usage?.total_tokens
  const facts = [run.finished_at && formatDuration(run.latency_ms), tokens && `${formatNumber(tokens)} token`].filter(Boolean).join(' · ')
  const link = <Link to={`/runs/${run.id}`} target="_blank" rel="noreferrer" className="text-[12px] text-primary hover:underline">运行 #{run.id}</Link>
  const trial = run.source === 'debug'
  return (
    <div className={SECTION}>
      <div className="flex min-h-7 items-center justify-between gap-2">
        <span className="text-[13px] font-semibold text-foreground">{debug.running ? '正在运行' : trial ? '试运行结果' : '正式运行的结果'}</span>
        <span className="flex items-center gap-1.5">
          {link}
          {!debug.running && (
            <button type="button" aria-label="清除画布上的运行状态" title="清除画布上的运行状态" onClick={debug.clear} className="flex size-7 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
              <X className="size-3.5" />
            </button>
          )}
        </span>
      </div>
      {run.status === 'failed' && <Notice tone="error" title={`运行失败${facts ? ` · ${facts}` : ''}`}><span className="break-words">{run.error}</span></Notice>}
      {run.status === 'cancelled' && <Notice tone="info" title={`已停止${facts ? ` · ${facts}` : ''}`}>{run.error}</Notice>}
      {run.status === 'success' && <JsonView title={`输出${facts ? ` · ${facts}` : ''}`} value={run.output?.output} maxHeight={180} empty="没有输出" />}
      {run.status === 'awaiting_review' && (trial
        ? <ReviewBox key={`${run.id}-${run.nodes.length}`} interrupt={run.output?.interrupt} busy={debug.busy} onReview={debug.review} />
        : <Notice title="等待人工审核">这是正式运行，请到运行记录里审批。</Notice>)}
      <NodeRunList key={run.id} rows={run.nodes} activeId={selected} onSelect={onSelectNode} />
    </div>
  )
}

export default function DebugPanel(p: Props) {
  const { debug } = p
  // 入参的输入框按开始节点声明的变量生成，画布上改了声明这里立刻跟着变
  const variables = useMemo(() => startVariablesOf(p.nodes), [p.nodes])
  const single = p.selected && SINGLE_RUN_TYPES.includes(p.selected.data.nodeType) ? p.selected : undefined
  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-col gap-3">
        <VariableFormFields variables={variables} values={debug.inputs} onChange={debug.setInputs} disabled={debug.running} idPrefix="test-wf" />
        {debug.running
          ? <Button variant="danger" size="md" icon={<Square />} disabled={debug.busy} onClick={() => void debug.stop()}>停止</Button>
          : <Button variant="primary" size="md" icon={<Play />} disabled={debug.busy} onClick={p.onStart}>{debug.busy ? '请稍候…' : '试运行'}</Button>}
        {!debug.run && <p className="m-0 text-[12px] leading-relaxed text-muted-foreground">按画布现在的样子跑一遍，不用先保存，也不影响线上版本。模型与接口会真实调用。</p>}
      </div>
      <RunResult debug={debug} selected={p.selected?.id} onSelectNode={p.onSelectNode} />
      {single && !debug.running && (
        <div className={SECTION}><SingleNodeRun key={`${single.id}-${debug.run?.id ?? 0}`} node={single} nodes={p.nodes} run={debug.run} toolParams={p.toolParams} /></div>
      )}
      {debug.workflowId !== null && (
        <div className={SECTION}>
          <RunHistory workflowId={debug.workflowId}currentId={debug.run?.id} finishedId={debug.running ? undefined : debug.run?.id} onOpen={(id) => void debug.open(id, p.nodes.map((n) => n.id))} />
        </div>
      )}
    </div>
  )
}
