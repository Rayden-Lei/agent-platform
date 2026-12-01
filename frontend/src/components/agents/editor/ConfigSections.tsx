import { useState, type ReactNode } from 'react'
import { Input } from '@/components/shadcn/input'
import { Label } from '@/components/shadcn/label'
import { Textarea } from '@/components/shadcn/textarea'
import { compactParams, type AgentDetail, type AgentInput, type ModelParams, type PromptRenderResult, type PromptTemplateRow } from '../../../api'
import type { RemoteSearch } from '../../../hooks/useOptionSearch'
import AgentTemplateFields from '../../prompt/AgentTemplateFields'
import ModelParamsFields from '../../models/ModelParamsFields'
import { MultiSelect, SingleSelect, type Option } from './OptionSelects'

// 装配页左栏：五个分区卡片（锚点导航用 EDITOR_SECTIONS 的 key 定位）。
// 整页的编辑态由装配页持有（values + onChange），这里只渲染与回传补丁，不发请求。
export const EDITOR_SECTIONS = [
  { key: 'basic', title: '基础信息' }, { key: 'model', title: '模型与参数' }, { key: 'prompt', title: '提示词' },
  { key: 'kb', title: '知识库' }, { key: 'tools', title: '工具' }, { key: 'skills', title: '技能' },
]
export const sectionId = (key: string) => `agent-section-${key}`

// 这三类被引用对象不进发布快照，在各自页面改了立即影响线上（docs/15 3.2"不随发布固化的依赖"）
const liveHint = (what: string) => `${what}本身在${what}页的修改（含启停、删除）不经发布，立即影响线上。`

// 分区卡片：section 上带 id，供左栏锚点跳转
function Section({ id, title, hint, children }: { id: string; title: string; hint?: string; children: ReactNode }) {
  return (
    <section id={sectionId(id)} className="mb-3 rounded-xl border border-border bg-card px-4 py-3.5">
      <h3 className="m-0 text-[14px] font-semibold text-foreground">{title}</h3>
      {hint && <p className="m-0 mt-1 text-[12.5px] leading-relaxed text-muted-foreground">{hint}</p>}
      <div className="mt-3 flex flex-col gap-3.5">{children}</div>
    </section>
  )
}

// 单个字段：标签 + 控件 + 错误（有错时错误顶掉说明文字，避免两行灰字挤在一起）
function Field({ label, htmlFor, error, hint, children }: {
  label: string
  htmlFor?: string
  error?: string
  hint?: ReactNode
  children: ReactNode
}) {
  return (
    <div className="flex flex-col gap-1.5">
      <Label htmlFor={htmlFor} className="text-[13px]">{label}</Label>
      {children}
      {error
        ? <p className="m-0 text-[12.5px] text-destructive">{error}</p>
        : hint && <p className="m-0 text-[12.5px] text-muted-foreground">{hint}</p>}
    </div>
  )
}

interface Props {
  values: AgentConfigValues
  onChange: (patch: Partial<AgentConfigValues>) => void
  // 模型 / 知识库 / 工具的选项已含当前选中的项（useAgentOptions 保证），超过一页时带 search 走服务端搜索
  modelOptions: Option[]
  modelDefaults: ModelParams // 当前模型的默认参数：参数区"留空继承"显示的值
  kbOptions: Option[]
  toolOptions: Option[]
  search: { model: RemoteSearch; kb: RemoteSearch; tool: RemoteSearch }
  skillOptions: Option[]
  templates: PromptTemplateRow[]
  onRenderTemplate: (templateId: number, variables: Record<string, string>) => Promise<PromptRenderResult>
}

/** 装配页的编辑态：草稿 → 表单值（页面持有，保存与调试都取这一份） */
export type AgentConfigValues = ReturnType<typeof toFormValues>

/**
 * 保存前的校验：返回每条错误文案，空对象表示可以保存。
 * 服务端同样会校验，这里只是提前拦住明显不合法的输入。
 */
export function validateAgentConfig(values: AgentConfigValues): Partial<Record<keyof AgentConfigValues, string>> {
  const errors: Partial<Record<keyof AgentConfigValues, string>> = {}
  if (!values.name.trim()) errors.name = '请填写名称'
  else if (values.name.length > 128) errors.name = '名称最多 128 个字符'
  if (!values.model_id) errors.model_id = '请选择模型'
  if ((values.kb_ids ?? []).length > 20) errors.kb_ids = '最多 20 个'
  if ((values.tool_ids ?? []).length > 20) errors.tool_ids = '最多 20 个'
  if ((values.skill_ids ?? []).length > 20) errors.skill_ids = '最多 20 个'
  return errors
}

export default function ConfigSections({ values, onChange, modelOptions, modelDefaults, kbOptions, toolOptions, search, skillOptions, templates, onRenderTemplate }: Props) {
  // 一进页面就飘红太吵：只有用户碰过（失焦过）的字段才显示错误
  const [touched, setTouched] = useState<Partial<Record<keyof AgentConfigValues, boolean>>>({})
  const touch = (key: keyof AgentConfigValues) => setTouched((t) => ({ ...t, [key]: true }))
  const errors = validateAgentConfig(values)
  const errorOf = (key: keyof AgentConfigValues) => (touched[key] ? errors[key] : undefined)

  return (
    <>
      <Section id="basic" title="基础信息">
        <Field label="名称" htmlFor="agent-name" error={errorOf('name')}>
          <Input
            id="agent-name"
            value={values.name}
            placeholder="例如：客服助手"
            aria-invalid={!!errorOf('name')}
            onChange={(e) => onChange({ name: e.target.value })}
            onBlur={() => touch('name')}
          />
        </Field>
        <Field label="描述" htmlFor="agent-desc" hint="写清楚这个智能体做什么、给谁用，发布后出现在对外资料里">
          <Textarea
            id="agent-desc"
            rows={3}
            value={values.description}
            placeholder="这个智能体做什么、给谁用"
            className="resize-y text-[13.5px]"
            onChange={(e) => onChange({ description: e.target.value })}
          />
        </Field>
      </Section>

      <Section id="model" title="模型与参数" hint={liveHint('模型')}>
        <Field label="模型" error={errorOf('model_id')}>
          <SingleSelect
            searchable
            search={search.model}
            placeholder="选择模型"
            invalid={!!errorOf('model_id')}
            value={values.model_id}
            onChange={(id) => { onChange({ model_id: id }); touch('model_id') }}
            options={modelOptions}
          />
        </Field>
        <div className="flex flex-col gap-1.5">
          <ModelParamsFields
            value={values.params}
            onChange={(params) => onChange({ params })}
            inherited={modelDefaults}
          />
          <p className="m-0 text-[12.5px] text-muted-foreground">留空继承模型默认；不同厂商支持的取值范围不同。</p>
        </div>
      </Section>

      <Section id="prompt" title="提示词">
        <AgentTemplateFields values={values} onChange={onChange} templates={templates} onRender={onRenderTemplate} />
      </Section>

      <Section id="kb" title="知识库" hint={liveHint('知识库')}>
        <Field label="检索的知识库" error={errorOf('kb_ids')} hint="对话时先检索这些知识库，再把片段注入提示词">
          <MultiSelect
            value={values.kb_ids}
            onChange={(ids) => { onChange({ kb_ids: ids }); touch('kb_ids') }}
            options={kbOptions}
            search={search.kb}
            placeholder="未绑定知识库"
            invalid={!!errorOf('kb_ids')}
          />
        </Field>
      </Section>

      <Section id="tools" title="工具" hint={liveHint('工具')}>
        <Field label="HTTP 工具" error={errorOf('tool_ids')} hint="内置的时间与计算器工具总是可用；这里绑定自定义 HTTP 工具">
          <MultiSelect
            value={values.tool_ids}
            onChange={(ids) => { onChange({ tool_ids: ids }); touch('tool_ids') }}
            options={toolOptions}
            search={search.tool}
            placeholder="未绑定 HTTP 工具"
            invalid={!!errorOf('tool_ids')}
          />
        </Field>
      </Section>

      {/* 技能与提示词分开：模板是「人设」，技能是「操作手册」，混在一张卡片里会让人以为是同一种东西 */}
      <Section
        id="skills"
        title="技能"
        hint={`技能只在需要时加载，不占常驻上下文；开启「常驻」的技能正文每轮都进提示词。${liveHint('技能')}`}
      >
        <Field
          label="可用的技能"
          error={errorOf('skill_ids')}
          hint="模型先看到技能名与说明，遇到对应任务时再调 load_skill 取正文"
        >
          <MultiSelect
            value={values.skill_ids}
            onChange={(ids) => { onChange({ skill_ids: ids }); touch('skill_ids') }}
            options={skillOptions}
            placeholder="未绑定技能"
            invalid={!!errorOf('skill_ids')}
          />
        </Field>
      </Section>
    </>
  )
}

// 草稿 → 表单值（PUT 是整体覆盖，所以编辑态要带上所有后端会读的字段）
export function toFormValues(a: AgentDetail) {
  return {
    name: a.name, description: a.description ?? '', system_prompt: a.system_prompt, model_id: a.model_id, params: a.params ?? {},
    kb_ids: a.kb_ids ?? [], tool_ids: a.tool_ids ?? [], skill_ids: a.skill_ids ?? [],
    use_template: !!a.prompt_template_id, prompt_template_id: a.prompt_template_id, prompt_variables: a.prompt_variables ?? {},
  }
}

// 表单值 → 保存请求。手填与模板二选一：用模板时 system_prompt 传空串由后端渲染；留空的参数键不提交（继承模型默认）
export function toPayload(values: Record<string, unknown>): AgentInput {
  const { use_template: useTemplate, ...rest } = values
  const base = rest as unknown as AgentInput
  const payload: AgentInput = useTemplate
    ? { ...base, system_prompt: '', prompt_variables: base.prompt_variables || {} }
    : { ...base, prompt_template_id: null, prompt_variables: {} }
  return { ...payload, params: compactParams(payload.params) }
}
