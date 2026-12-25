import { Input } from '@/components/shadcn/input'
import { Label } from '@/components/shadcn/label'
import type { ModelRow } from '../../api'
import type { OptionSource } from '../../hooks/useOptionSearch'
import { REF_CONFIGURABLE } from './palette'
import { ACTION_NODE_TYPES, type QuestionClass } from './edgeBranches'
import ClassifierFields from './ClassifierFields'
import ErrorHandlingFields from './ErrorHandlingFields'
import RefInput, { ExpressionInput, type RefContext } from './RefInput'
import type { VarGroup } from './variables'
import { Choices, DeclarationList, Field, NumberInput, TextArea } from './formControls'

// 节点配置表单：按节点类型渲染控件；config ↔ 表单值的双向转换也放在这里，
// 编辑器只负责"点击节点回填、改动时收集写回"。
// 受控：值与回传由编辑器的 values/onChange 决定（不再依赖 antd Form 的字段注册）。

// 已存 config 回填到表单（args 等对象字段序列化成 JSON 文本，方便用户直接改）
export function configToFormValues(config: any) {
  const c = config || {}
  return {
    agent_id: c.agent_id, tool_name: c.tool_name, expression: c.expression, prompt: c.prompt,
    argsStr: c.args ? JSON.stringify(c.args) : '', kb_id: c.kb_id, top_k: c.top_k || 4, code: c.code,
    url: c.url, method: c.method || 'POST', count: c.count || 1, instruction: c.instruction,
    // 出站白名单：逗号分隔文本 ↔ 数组。空表示不允许访问任何地址（服务端同样拒绝）
    allowedHosts: Array.isArray(c.allowed_hosts) ? c.allowed_hosts.join(', ') : '',
    input_ref: c.input_ref, output_field: c.output_field,
    model_id: c.model_id, classes: (Array.isArray(c.classes) ? c.classes : []) as QuestionClass[],
    // 开始节点：输入变量声明（docs/15 WF-04）；结束节点：输出声明。未声明时为空数组，行为同存量图
    variables: Array.isArray(c.variables) ? c.variables : [],
    outputs: Array.isArray(c.outputs) ? c.outputs : [],
    // 工具节点：按参数声明逐字段填的值（字符串形式，允许 {{引用}}）；非字符串常量序列化回文本
    argValues: Object.fromEntries(
      Object.entries(c.args || {}).map(([k, v]) => [k, typeof v === 'string' ? v : JSON.stringify(v)]),
    ) as Record<string, string>,
    // 失败处理（docs/15 WF-10）：没配时是引擎默认值（不重试、失败终止、HTTP 30 秒）
    retryCount: c.error_handling?.max_retries ?? 0,
    retryInterval: c.error_handling?.retry_interval_ms ?? 1000,
    timeoutS: c.error_handling?.timeout_s ?? 30,
    onError: c.error_handling?.on_error ?? 'fail',
    defaultOutputStr: c.error_handling?.default_output !== undefined ? JSON.stringify(c.error_handling.default_output, null, 2) : '',
  }
}

// 按节点类型把表单字段收集成 config（各类型字段不同）；JSON 文本字段先解析校验，
// 不过时返回出错字段名，编辑器据此把该字段标红、不写回节点
export function collectNodeConfig(nodeType: string, vals: any, toolParams?: any): { config: any } | { error: string; field: string } {
  let config: any = {}
  if (nodeType === 'agent') { config = { agent_id: vals.agent_id }; if (vals.prompt) config.prompt = vals.prompt }
  if (nodeType === 'tool') {
    config = { tool_name: vals.tool_name }
    const properties = toolParams?.properties as Record<string, { type?: string }> | undefined
    if (properties && Object.keys(properties).length) {
      // 工具声明了参数：按字段填，值可以是常量也可以整串写成 {{start.xxx}} 之类的引用
      const args: Record<string, unknown> = {}
      Object.entries(properties).forEach(([name, prop]) => {
        const raw = vals.argValues?.[name]
        if (raw === undefined || raw === '') return
        const text = String(raw).trim()
        if (text.startsWith('{{') && text.endsWith('}}')) { args[name] = text; return }
        if (prop.type === 'number' || prop.type === 'integer') {
          const n = Number(text)
          if (Number.isNaN(n)) { return }
          args[name] = prop.type === 'integer' ? Math.trunc(n) : n
          return
        }
        if (prop.type === 'boolean') { args[name] = text === 'true'; return }
        args[name] = text
      })
      if (Object.keys(args).length) config.args = args
    } else if (vals.argsStr) {
      try { config.args = JSON.parse(vals.argsStr) } catch { return { error: '参数 JSON 格式错误', field: 'argsStr' } }
    }
  }
  if (nodeType === 'condition') config = { expression: vals.expression }
  if (nodeType === 'classifier') {
    config = { model_id: vals.model_id, classes: vals.classes }
    if (vals.instruction) config.instruction = vals.instruction
    if (vals.input_ref) config.input_ref = vals.input_ref
  }
  if (nodeType === 'kb_retrieval') config = { kb_id: vals.kb_id, top_k: vals.top_k || 4 }
  if (nodeType === 'code') config = { code: vals.code || '' }
  if (nodeType === 'http') {
    config = { url: vals.url, method: vals.method || 'POST', allowed_hosts: splitHosts(vals.allowedHosts) }
  }
  if (nodeType === 'loop') { config = { count: vals.count || 1 }; if (vals.expression) config.expression = vals.expression }
  if (nodeType === 'human_review') { config = { instruction: vals.instruction || '请审核' } }
  if (REF_CONFIGURABLE.includes(nodeType)) {
    if (vals.input_ref) config.input_ref = vals.input_ref
    if (vals.output_field) config.output_field = vals.output_field
  }
  // 失败处理：只有动作节点写这个键；全部取默认值时不写，存量图的 config 保持不变
  if (ACTION_NODE_TYPES.includes(nodeType)) {
    const eh: Record<string, unknown> = {}
    const retries = Number(vals.retryCount)
    if (Number.isFinite(retries) && retries > 0) eh.max_retries = Math.trunc(retries)
    const interval = Number(vals.retryInterval)
    if (Number.isFinite(interval) && interval !== 1000) eh.retry_interval_ms = Math.trunc(interval)
    const timeout = Number(vals.timeoutS)
    if (nodeType === 'http' && Number.isFinite(timeout) && timeout !== 30) eh.timeout_s = timeout
    const onError = vals.onError || 'fail'
    if (onError !== 'fail') eh.on_error = onError
    if (onError === 'default') {
      const text = String(vals.defaultOutputStr ?? '').trim()
      if (!text) return { error: '选择使用默认输出时必须填写默认输出', field: 'defaultOutputStr' }
      try {
        eh.default_output = JSON.parse(text)
      } catch {
        return { error: '默认输出 JSON 格式错误', field: 'defaultOutputStr' }
      }
    }
    if (Object.keys(eh).length) config.error_handling = eh
  }
  // 汇聚节点输出是 {分支末节点 id: 输出} 字典，只允许用 output_field 从中取字段
  if (nodeType === 'join' && vals.output_field) config.output_field = vals.output_field
  // 开始 / 结束节点：声明是唯一依据（运行表单按它生成），字段规则与后端 io_contract 一致——
  // 名字必须以字母或下划线开头，重名或超量由后端保存时 400，这里只做"空行提示"
  if (nodeType === 'start') {
    const vars = (vals.variables || []).filter((v: any) => (v?.name || '').trim())
    if (vars.length) config.variables = vars.map((v: any) => ({
      name: String(v.name).trim(), type: v.type || 'text',
      description: v.description || '', ...(v.default !== undefined && v.default !== '' ? { default: v.default } : {}),
    }))
  }
  if (nodeType === 'end') {
    const outs = (vals.outputs || []).filter((o: any) => (o?.name || '').trim())
    if (outs.length) config.outputs = outs.map((o: any) => ({ name: String(o.name).trim(), ref: String(o.ref || '').trim() }))
  }
  return { config }
}

export type NodeFormValues = ReturnType<typeof configToFormValues>

interface Props {
  nodeType: string
  values: NodeFormValues
  onChange: (patch: Partial<NodeFormValues>) => void
  errorField?: string | null
  // 下拉数据源：items 是当前列出的（第一页或搜索结果），find 在拿到过的全部条目里查已选中项的名称
  agents: OptionSource<any>
  tools: OptionSource<any>
  kbs: OptionSource<any>
  models: OptionSource<ModelRow>
  // 当前选中工具的参数声明（tools.config.parameters）：有声明时按字段渲染，没有才退回 JSON 文本框
  toolParams?: any
  // 这个节点能引用的变量，以及条件表达式里能写的变量名（variables.ts）
  refs: RefContext
  expressionVars: VarGroup[]
}

/** 逗号/换行分隔的白名单文本 → 数组。空项丢掉，避免 ["", ""] 这种脏数据进 config。 */
function splitHosts(text?: string): string[] {
  return (text ?? '')
    .split(/[,，\s]+/)
    .map((s) => s.trim())
    .filter(Boolean)
}

const HINT = 'text-[12px] leading-relaxed text-muted-foreground'

export default function NodeConfigForm({ nodeType, values, onChange, errorField, agents, tools, kbs, models, toolParams, refs, expressionVars }: Props) {
  const bad = (f: string) => errorField === f
  const properties = (toolParams?.properties || {}) as Record<string, { type?: string; description?: string; enum?: string[] }>
  const required = new Set<string>(toolParams?.required || [])
  return (
    <div className="flex flex-col gap-3">
      {nodeType === 'agent' && (<>
        <Field label="选择智能体">
          <Choices value={values.agent_id} options={agents.items.map((a: any) => ({ value: a.id, label: a.name }))} search={agents} selectedLabel={agents.find(values.agent_id)?.name} placeholder="选择智能体" onChange={(v) => onChange({ agent_id: v })} />
        </Field>
        <Field label="提示词覆盖(可选)">
          <TextArea value={values.prompt} onChange={(v) => onChange({ prompt: v })} placeholder="留空则用默认提示词" />
        </Field>
      </>)}
      {nodeType === 'tool' && (<>
        <Field label="选择工具">
          {/* 工具按名称引用：没加载到也直接显示名称，不必补取 */}
          <Choices value={values.tool_name} options={tools.items.map((t: any) => ({ value: t.name, label: t.name }))} search={tools} selectedLabel={values.tool_name} placeholder="选择工具" onChange={(v) => onChange({ tool_name: v, argValues: {} })} />
        </Field>
        {/* 参数按工具的参数声明逐字段填（docs/17 §3）：要填的 key 由声明决定，用户不用再猜 */}
        {Object.keys(properties).length > 0 ? (
          <div className="flex flex-col gap-2">
            <Label className="text-[12.5px]">参数</Label>
            {Object.entries(properties).map(([name, prop]) => (
              <div key={name} className="flex flex-col gap-1">
                <div className="text-[12px] text-muted-foreground">
                  {name}{required.has(name) ? '（必填）' : ''}{prop.type && prop.type !== 'string' ? ` · ${prop.type}` : ''}
                </div>
                <RefInput
                  value={values.argValues?.[name]}
                  onChange={(v) => onChange({ argValues: { ...(values.argValues || {}), [name]: v } })}
                  placeholder={prop.description || '填固定值，或点右侧选变量'}
                  refs={refs}
                  ariaLabel={`参数 ${name}`}
                />
              </div>
            ))}
            <p className={`m-0 ${HINT}`}>可以填固定值，也可以选一个变量；留空即不传这个参数。</p>
          </div>
        ) : (
          <Field label="参数(JSON,可选)" error={bad('argsStr')}>
            <TextArea value={values.argsStr} onChange={(v) => onChange({ argsStr: v })} placeholder="留空则用上游输出；该工具没有参数声明" />
          </Field>
        )}
      </>)}
      {nodeType === 'condition' && (
        <Field label="条件表达式">
          <ExpressionInput value={values.expression} onChange={(v) => onChange({ expression: v })} placeholder="len(output) > 5" groups={expressionVars} ariaLabel="条件表达式" />
        </Field>
      )}
      {nodeType === 'classifier' && <ClassifierFields values={values} onChange={onChange} models={models} refs={refs} />}
      {nodeType === 'kb_retrieval' && (<>
        <Field label="选择知识库">
          <Choices value={values.kb_id} options={kbs.items.map((k: any) => ({ value: k.id, label: k.name }))} search={kbs} selectedLabel={kbs.find(values.kb_id)?.name} placeholder="选择知识库" onChange={(v) => onChange({ kb_id: v })} />
        </Field>
        <Field label="召回数量 Top K"><NumberInput value={values.top_k} min={1} max={20} onChange={(v) => onChange({ top_k: v })} /></Field>
      </>)}
      {nodeType === 'code' && (
        <Field label="Python 代码">
          <TextArea rows={6} value={values.code} onChange={(v) => onChange({ code: v })} placeholder="可用变量 input(上游输出)，把结果赋给 result" />
        </Field>
      )}
      {nodeType === 'http' && (<>
        <Field label="请求 URL"><Input value={values.url ?? ''} onChange={(e) => onChange({ url: e.target.value })} placeholder="https://api.example.com/xxx" className="h-8 text-[12.5px]" /></Field>
        <Field label="方法">
          <Choices value={values.method} options={[{ value: 'GET', label: 'GET' }, { value: 'POST', label: 'POST' }]} placeholder="选择方法" onChange={(v) => onChange({ method: v })} />
        </Field>
        {/* 出站白名单与工具行同一规则：空 = 拒绝。内网地址（含云元数据）一律拒绝，填了白名单也只放行名单内的域名 */}
        <Field label="允许访问的域名（必填）">
          <Input
            value={values.allowedHosts ?? ''}
            onChange={(e) => onChange({ allowedHosts: e.target.value })}
            placeholder="api.example.com, *.openai.com"
            className="h-8 text-[12.5px]"
          />
          <p className="m-0 mt-1 text-[11.5px]" style={{ color: 'var(--fg-subtle)' }}>
            逗号分隔，支持 *.example.com 通配。不填这个节点会被拒绝执行；内网与云元数据地址始终禁止。
          </p>
        </Field>
      </>)}
      {nodeType === 'loop' && (<>
        <Field label="循环次数"><NumberInput value={values.count} min={1} max={100} onChange={(v) => onChange({ count: v })} /></Field>
        <Field label="循环条件(可选,优先于次数)">
          <ExpressionInput value={values.expression} onChange={(v) => onChange({ expression: v })} placeholder="如 loop_index < 5" groups={expressionVars} ariaLabel="循环条件" />
        </Field>
      </>)}
      {nodeType === 'human_review' && (
        <Field label="审核说明"><Input value={values.instruction ?? ''} onChange={(e) => onChange({ instruction: e.target.value })} placeholder="请人工确认后通过" className="h-8 text-[12.5px]" /></Field>
      )}
      {REF_CONFIGURABLE.includes(nodeType) && (<>
        <Field label="输入(可选)">
          <RefInput value={values.input_ref} onChange={(v) => onChange({ input_ref: v })} placeholder="留空 = 上一个节点的输出" refs={refs} ariaLabel="输入" />
        </Field>
        <Field label="输出字段(可选)"><Input value={values.output_field ?? ''} onChange={(e) => onChange({ output_field: e.target.value })} placeholder="留空=完整输出；如 data.items" className="h-8 text-[12.5px]" /></Field>
      </>)}
      {ACTION_NODE_TYPES.includes(nodeType) && (
        <ErrorHandlingFields nodeType={nodeType} values={values} onChange={onChange} errorField={errorField} />
      )}
      {nodeType === 'join' && (<>
        <p className={`m-0 ${HINT}`}>等全部分支完成后输出 {'{分支末节点 id: 输出}'}，后续节点默认以它为输入。</p>
        <Field label="输出字段(可选)"><Input value={values.output_field ?? ''} onChange={(e) => onChange({ output_field: e.target.value })} placeholder="如 node_xxx.data 从汇聚字典中取字段" className="h-8 text-[12.5px]" /></Field>
      </>)}
      {nodeType === 'parallel' && <p className={`m-0 ${HINT}`}>从本节点拉出 2 条以上连线即为并行分支（不需要分支值）；每条分支须为线性链并汇到同一个汇聚节点。</p>}
      {nodeType === 'start' && (
        <DeclarationList
          label="输入变量"
          hint="运行这个工作流时要填的项。声明之后，运行弹窗、定时任务与测试运行都按它生成输入框；下游节点用 {{start.变量名}} 引用。没有默认值的即为必填。"
          rows={values.variables || []}
          fields={[
            { key: 'name', placeholder: '变量名，如 question', width: '34%' },
            { key: 'type', kind: 'type' },
            { key: 'default', placeholder: '默认值（可空）' },
            { key: 'description', placeholder: '说明（可空）' },
          ]}
          onChange={(rows) => onChange({ variables: rows })}
        />
      )}
      {nodeType === 'end' && (
        <DeclarationList
          label="输出"
          hint="运行结果返回哪些字段。不声明时，输出就是上游最后一个节点的输出；声明后输出是 {输出名: 值}。"
          rows={values.outputs || []}
          fields={[
            { key: 'name', placeholder: '输出名，如 answer', width: '34%' },
            { key: 'ref', kind: 'ref', placeholder: '点右侧选变量' },
          ]}
          refs={refs}
          onChange={(rows) => onChange({ outputs: rows })}
        />
      )}
    </div>
  )
}
