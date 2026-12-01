import { useEffect, useMemo, useRef } from 'react'
import { toast } from 'sonner'
import { listKBs, listModels, listPromptTemplates, listTools, OPTIONS_PAGE, type AgentDetail, type KnowledgeBaseRow, type ModelRow, type PromptTemplateRow, type ToolRow } from '../../../api'
import { useOptionSearch } from '../../../hooks/useOptionSearch'
import { errorText } from '../../../utils/errors'
import type { Option } from './OptionSelects'

interface Selected { model_id?: number | null; kb_ids?: number[]; tool_ids?: number[] }

const modelLabel = (m: { name: string; is_enabled: boolean }) => (m.is_enabled ? m.name : `${m.name}（已停用）`)
// MCP 工具要标出来源服务器：名字是 {server}_{remote} 拼的，光看名字认不出来
const toolLabel = (t: { name: string; is_enabled: boolean; type?: string; mcp_server_name?: string | null }) =>
  (t.is_enabled ? t.name : `${t.name}（已停用）`) + (t.type === 'mcp' && t.mcp_server_name ? ` · MCP ${t.mcp_server_name}` : '')

// 选项 = 当前列出的 + 已选中但不在其中的：后者先在拿到过的条目里查名称，查不到用详情带回的已绑定对象，
// 都没有才显示编号。不补的话，搜索结果里没有已选项时多选触发器的"已选 N 个"会少算、单选显示成占位符；
// 管理员绑上的受限知识库对开发者本来就不在列表里（docs/15 KB-01），同样靠这里补回来。
function withSelected(listed: Option[], selected: number[], resolve: (id: number) => Option | undefined, what: string): Option[] {
  const seen = new Set(listed.map((o) => o.value))
  const extra = selected.filter((id) => !seen.has(id)).map((id) => resolve(id) ?? { value: id, label: `${what} #${id}` })
  return [...listed, ...extra]
}

function nameMap(...lists: { id: number; name: string }[][]): Record<number, string> {
  const map: Record<number, string> = {}
  lists.forEach((list) => list.forEach((x) => { map[x.id] = x.name }))
  return map
}

// 装配页下拉的数据源（docs/09 第 3 节）：模型 / 知识库 / 工具各取第一页，超过一页时下拉改服务端按名称搜；
// 提示词模板仍只取第一页（模板选择器在 AgentTemplateFields 里，没有搜索框）。
// 返回的 names 给发布弹窗的差异对比显示名称，口径同上：拿到过的 + 已绑定的。
export function useAgentOptions(agent: AgentDetail | null, values: Selected | null) {
  const models = useOptionSearch<ModelRow>(listModels, (m) => m.id, { errorText: '加载模型失败' })
  const kbs = useOptionSearch<KnowledgeBaseRow>(listKBs, (k) => k.id, { errorText: '加载知识库失败' })
  const tools = useOptionSearch<ToolRow>(listTools, (t) => t.id, { errorText: '加载工具失败' })
  const templates = useOptionSearch<PromptTemplateRow>(listPromptTemplates, (t) => t.id, { errorText: '加载提示词模板失败' })

  // 模型要整行（默认参数用来显示"继承自模型"的值），详情里只带名称：已绑定的模型不在第一页时按名称搜一次补上
  const boundModel = agent?.model ?? null
  const askedModel = useRef<number | null>(null)
  const { remote: modelsRemote, find: findModel, remember: rememberModels } = models
  useEffect(() => {
    if (!boundModel || !modelsRemote || findModel(boundModel.id) || askedModel.current === boundModel.id) return
    askedModel.current = boundModel.id
    listModels({ ...OPTIONS_PAGE, q: boundModel.name.slice(0, 64) })
      .then((p) => rememberModels(p.items.filter((m) => m.id === boundModel.id)))
      .catch((e) => toast.error(errorText(e, '加载已绑定的模型失败')))
  }, [boundModel, modelsRemote, findModel, rememberModels])

  const modelId = values?.model_id ?? null
  const kbIds = values?.kb_ids
  const toolIds = values?.tool_ids
  const { items: modelItems } = models
  const { items: kbItems, find: findKb } = kbs
  const { items: toolItems, find: findTool } = tools
  const modelOptions = useMemo(() => withSelected(
    modelItems.map((m) => ({ value: m.id, label: modelLabel(m), disabled: !m.is_enabled })),
    modelId ? [modelId] : [],
    (id) => { const m = findModel(id) ?? (boundModel?.id === id ? boundModel : undefined); return m ? { value: id, label: modelLabel(m), disabled: !m.is_enabled } : undefined },
    '模型',
  ), [modelItems, findModel, modelId, boundModel])
  const kbOptions = useMemo(() => withSelected(
    kbItems.map((k) => ({ value: k.id, label: k.name })),
    kbIds ?? [],
    (id) => { const k = findKb(id) ?? agent?.knowledge_bases.find((b) => b.id === id); return k ? { value: id, label: k.name } : undefined },
    '知识库',
  ), [kbItems, findKb, kbIds, agent])
  const toolOptions = useMemo(() => withSelected(
    toolItems.map((t) => ({ value: t.id, label: toolLabel(t) })),
    toolIds ?? [],
    (id) => { const t = findTool(id) ?? agent?.tools.find((b) => b.id === id); return t ? { value: id, label: toolLabel(t) } : undefined },
    '工具',
  ), [toolItems, findTool, toolIds, agent])

  const names = useMemo(() => ({
    model: nameMap(boundModel ? [boundModel] : [], [...models.known.values()]),
    kb: nameMap(agent?.knowledge_bases ?? [], [...kbs.known.values()]),
    tool: nameMap(agent?.tools ?? [], [...tools.known.values()]),
    // 快照里只存 skill_ids，名称取详情附带的已绑定技能（显示名比 name 好认）
    skill: Object.fromEntries((agent?.skills ?? []).map((s) => [s.id, s.display_name])),
  }), [boundModel, models.known, kbs.known, tools.known, agent])

  const error = models.error || kbs.error || tools.error || templates.error
  const reload = () => { models.reload(); kbs.reload(); tools.reload(); templates.reload() }
  return {
    modelOptions, kbOptions, toolOptions, templates: templates.items,
    // 当前模型的默认参数：装配页参数区显示"留空继承"的值
    modelDefaults: (modelId ? findModel(modelId)?.default_params : undefined) ?? {},
    search: { model: models, kb: kbs, tool: tools },
    names, error, reload,
  }
}
