import type { ReactNode } from 'react'
import { Copy } from 'lucide-react'
import { toast } from 'sonner'
import type { AgentDetail } from '../../api'
import Notice from '../common/Notice'
import ResourceLink from '../common/ResourceLink'
import StatusTag from '../common/StatusTag'
import Badge from '../ui/Badge'
import Button from '../ui/Button'
import { InfoItem, InfoList } from '../ui/InfoList'
import Panel from '../ui/Panel'
import { formatDateTime } from '../../utils/time'

// 智能体详情概览：左边是它"怎么说话"（系统提示词、开场白），右边是它"用什么"（模型、工具、知识库、技能，可跳转）。
interface Props { agent: AgentDetail }

const None = ({ children }: { children: ReactNode }) => <span className="text-muted-foreground">{children}</span>

// 一组可跳转的绑定对象：每行一个，名字长也不会挤成一团
function BindingList<T extends { id: number }>({ items, empty, render }: { items: T[]; empty: string; render: (item: T) => ReactNode }) {
  if (!items.length) return <None>{empty}</None>
  return (
    <ul className="m-0 flex list-none flex-col gap-1 p-0">
      {items.map((item) => <li key={item.id} className="flex min-w-0 flex-wrap items-center gap-1.5">{render(item)}</li>)}
    </ul>
  )
}

export default function AgentOverview({ agent }: Props) {
  const missing = [
    ...agent.missing_tool_ids.map((i) => `工具 #${i}`),
    ...agent.missing_kb_ids.map((i) => `知识库 #${i}`),
    ...agent.missing_skill_ids.map((i) => `技能 #${i}`),
  ]
  const params = Object.entries(agent.params || {})
  const variables = Object.entries(agent.prompt_variables || {})
  const { opening_statement: opening, starter_questions: questions } = agent.chat_config
  const copyPrompt = () => navigator.clipboard?.writeText(agent.system_prompt).then(() => toast.success('已复制'))

  return (
    <div className="flex flex-col gap-3">
      {missing.length > 0 && (
        <Notice title="绑定的对象已被删除">{missing.join('、')} 已不存在，重新保存智能体即可清理。</Notice>
      )}
      {agent.model && !agent.model.is_enabled && <Notice tone="error" title="绑定的模型已停用，对话会返回“模型不可用”" />}

      <div className="grid grid-cols-1 items-start gap-3 lg:grid-cols-3">
        <div className="flex min-w-0 flex-col gap-3 lg:col-span-2">
          <Panel
            title="系统提示词"
            subtitle={agent.prompt_template ? '由模板渲染，重新保存即按最新版本更新' : undefined}
            extra={agent.system_prompt && <Button variant="ghost" icon={<Copy />} onClick={copyPrompt}>复制</Button>}
          >
            {agent.system_prompt
              ? <div className="text-[13.5px] leading-[1.75] break-words whitespace-pre-wrap text-foreground">{agent.system_prompt}</div>
              : <None>没有填写系统提示词</None>}
          </Panel>

          {(opening || questions.length > 0) && (
            <Panel title="开场白与开场问题">
              {opening && <p className="m-0 text-[13.5px] leading-[1.75] whitespace-pre-wrap text-foreground">{opening}</p>}
              {questions.length > 0 && (
                <ul className={`m-0 flex list-none flex-wrap gap-2 p-0 ${opening ? 'mt-3' : ''}`}>
                  {questions.map((q) => <li key={q} className="rounded-lg bg-secondary px-2.5 py-1 text-[12.5px] text-muted-foreground">{q}</li>)}
                </ul>
              )}
            </Panel>
          )}
        </div>

        <Panel title="配置">
          <InfoList bare cols={1}>
            <InfoItem label="模型">
              {agent.model ? (
                <span className="flex flex-wrap items-center gap-1.5">
                  <ResourceLink type="model" id={agent.model.id} name={agent.model.name} />
                  <span className="text-[12px] text-muted-foreground">{agent.model.model_name}</span>
                  {!agent.model.is_enabled && <Badge tone="danger">已停用</Badge>}
                </span>
              ) : '-'}
            </InfoItem>
            {params.length > 0 && (
              <InfoItem label="模型参数">
                <span className="flex flex-wrap gap-x-4 gap-y-1">
                  {params.map(([k, v]) => <span key={k} className="tabular-nums"><span className="text-muted-foreground">{k}</span> {typeof v === 'object' ? JSON.stringify(v) : String(v)}</span>)}
                </span>
              </InfoItem>
            )}
            {agent.prompt_template && (
              <InfoItem label="提示词模板">
                <span className="flex flex-wrap items-center gap-1.5">
                  <ResourceLink type="template" id={agent.prompt_template.id} name={agent.prompt_template.name} />
                  <Badge tone={agent.prompt_template_outdated ? 'warning' : 'neutral'}>
                    {agent.prompt_template_outdated ? `绑定 v${agent.prompt_template_version}，已有 v${agent.prompt_template.version}` : `v${agent.prompt_template_version}`}
                  </Badge>
                </span>
              </InfoItem>
            )}
            {agent.prompt_template && variables.length > 0 && (
              <InfoItem label="模板变量">
                <span className="flex flex-col gap-1">{variables.map(([k, v]) => <span key={k}><span className="text-muted-foreground">{k}</span> {String(v)}</span>)}</span>
              </InfoItem>
            )}
            <InfoItem label="工具">
              <BindingList items={agent.tools} empty="只有内置工具" render={(t) => (
                <><ResourceLink type="tool" id={t.id} name={t.name} />{!t.is_enabled && <Badge tone="warning">已停用</Badge>}</>
              )} />
            </InfoItem>
            <InfoItem label="知识库">
              <BindingList items={agent.knowledge_bases} empty="未绑定" render={(k) => (
                <><ResourceLink type="kb" id={k.id} name={k.name} />{!k.is_public && <StatusTag domain="visibility" value={k.is_public} />}</>
              )} />
            </InfoItem>
            <InfoItem label="技能">
              <BindingList items={agent.skills} empty="未绑定" render={(s) => (
                <>
                  <span title={s.name}>{s.display_name}</span>
                  {s.always_on && <Badge tone="neutral">常驻</Badge>}
                  {!s.is_enabled && <Badge tone="warning">已停用</Badge>}
                </>
              )} />
            </InfoItem>
            <InfoItem label="历史消息">{agent.chat_config.history_messages === null ? '跟随全局' : agent.chat_config.history_messages === 0 ? '不带，每个问题单独回答' : `最近 ${agent.chat_config.history_messages} 条`}</InfoItem>
            <InfoItem label="工具轮数上限">{agent.chat_config.max_tool_iterations === null ? '跟随全局' : `${agent.chat_config.max_tool_iterations} 轮`}</InfoItem>
            <InfoItem label="上传文件">{agent.chat_config.allow_attachments ? '允许登录用户上传' : '未开启'}</InfoItem>
            <InfoItem label="追问建议">{agent.chat_config.suggested_questions ? '已开启' : '未开启'}</InfoItem>
            <InfoItem label="创建时间">{formatDateTime(agent.created_at)}</InfoItem>
          </InfoList>
        </Panel>
      </div>
    </div>
  )
}
