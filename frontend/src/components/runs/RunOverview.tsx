import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'
import type { RunDetail } from '../../api'
import AnswerMarkdown from '../chat/AnswerMarkdown'
import ContentHidden from '../common/ContentHidden'
import JsonView from '../common/JsonView'
import Notice from '../common/Notice'
import ResourceLink from '../common/ResourceLink'
import { InfoItem, InfoList } from '../ui/InfoList'
import Panel from '../ui/Panel'
import { conversationResource } from './conversationResource'
import { useAuth } from '../../store/auth'
import { formatCost, formatNumber } from '../../utils/format'
import { formatDateTime } from '../../utils/time'

// 运行详情概览：失败原因 / 待审核信息在最前，左边是输入与输出，右边是关联信息。
// 归属、触发、开始与耗时在页头已有，这里不重复。
interface Props { run: RunDetail }

// 对话运行的输入输出就是一句问题、一段回答，按文字显示；工作流的是结构化数据，按 JSON 显示
function textOf(value: unknown, key: string): string | null {
  if (!value || typeof value !== 'object') return null
  const text = (value as Record<string, unknown>)[key]
  return typeof text === 'string' && text ? text : null
}

function Content({ title, text, value, markdown }: { title: string; text: string | null; value: unknown; markdown?: boolean }) {
  if (text === null) return <JsonView title={title} value={value} maxHeight={320} empty="没有内容" />
  let body: ReactNode = <div className="text-[13.5px] leading-[1.75] break-words whitespace-pre-wrap text-foreground">{text}</div>
  if (markdown) body = <div className="text-[13.5px]"><AnswerMarkdown content={text} /></div>
  return <Panel title={title}>{body}</Panel>
}

export default function RunOverview({ run }: Props) {
  const userId = useAuth((s) => s.user?.id as number | undefined)
  const interrupt = (run.output as { interrupt?: unknown } | null)?.interrupt
  const rerunOf = run.input?.rerun_of // 由运行记录页"重跑"发起的，记着从哪条来的
  const isChat = run.run_type === 'chat'
  const usage = run.token_usage
  return (
    <div className="flex flex-col gap-3">
      {run.status === 'awaiting_review' && (
        <Notice title="等待人工审核">
          {textOf(interrupt, 'instruction') ?? '工作流停在审核节点，通过后继续执行；拒绝则走驳回分支，没有画驳回分支的直接结束。'}
          {run.source === 'debug' && <div>这是编辑器里的试运行，请发起人回编辑器审批；30 分钟没有处理会自动结束。</div>}
        </Notice>
      )}
      {run.error && (
        <Notice tone={run.status === 'cancelled' ? 'warning' : 'error'} title={run.status === 'cancelled' ? '运行已取消' : '运行失败'}>
          <span className="break-words whitespace-pre-wrap text-foreground">{run.error}</span>
        </Notice>
      )}

      <div className="grid grid-cols-1 items-start gap-3 lg:grid-cols-3">
        <div className="flex min-w-0 flex-col gap-3 lg:col-span-2">
          {run.content_hidden ? <ContentHidden /> : (
            <>
              <Content title="输入" text={isChat ? textOf(run.input, 'message') : null} value={run.input} />
              <Content title="输出" text={isChat ? textOf(run.output, 'content') : null} value={run.output} markdown />
            </>
          )}
        </div>

        <Panel title="关联信息">
          <InfoList bare cols={1}>
            {run.model_id && <InfoItem label="模型"><ResourceLink type="model" id={run.model_id} name={run.model_name} /></InfoItem>}
            {run.fallback_from_model_id && (
              <InfoItem label="切换自">
                <span className="flex flex-wrap items-center gap-1.5">
                  <ResourceLink type="model" id={run.fallback_from_model_id} name={run.fallback_from_model_name} />
                  <span className="text-[12px] text-muted-foreground">当时不可用，由备用模型回答</span>
                </span>
              </InfoItem>
            )}
            {run.conversation_id && !run.content_hidden && (
              <InfoItem label="会话"><ResourceLink type={conversationResource(run, userId)} id={run.conversation_id} name={`会话 #${run.conversation_id}`} /></InfoItem>
            )}
            {run.schedule_id && <InfoItem label="由定时任务触发"><ResourceLink type="schedule" id={run.schedule_id} name={`定时任务 #${run.schedule_id}`} /></InfoItem>}
            {typeof rerunOf === 'number' && <InfoItem label="重跑自"><Link to={`/runs/${rerunOf}`} className="text-primary hover:underline">运行 #{rerunOf}</Link></InfoItem>}
            <InfoItem label="结束时间">{formatDateTime(run.finished_at)}</InfoItem>
            <InfoItem label="Token">
              {usage?.total_tokens ? (
                <span className="tabular-nums">
                  {formatNumber(usage.total_tokens)}
                  <span className="ml-1.5 text-[12px] text-muted-foreground">输入 {formatNumber(usage.prompt_tokens ?? 0)} · 输出 {formatNumber(usage.completion_tokens ?? 0)}</span>
                </span>
              ) : '-'}
            </InfoItem>
            {run.model_id && <InfoItem label="成本">{formatCost(run.cost)}</InfoItem>}
          </InfoList>
        </Panel>
      </div>
    </div>
  )
}
