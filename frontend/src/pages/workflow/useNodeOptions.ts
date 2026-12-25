import { useEffect, useMemo, useRef } from 'react'
import { toast } from 'sonner'
import { listAgents, listKBs, listModels, listTools, OPTIONS_PAGE, type ModelRow, type Page, type PageQuery } from '../../api'
import { useOptionSearch } from '../../hooks/useOptionSearch'
import { errorText } from '../../utils/errors'
import type { FlowNodeType } from './palette'

// 节点配置面板下拉的数据源：智能体 / 工具 / 知识库各取第一页（100 条），超过一页时下拉改服务端按名称搜（docs/09 第 3 节）。
// ready 表示三者第一页都已返回（失败也算，避免摘要一直不出）；names 是拿到过的全部智能体与知识库，给节点摘要查名称用。
//
// 画布上已有节点引用的对象可能不在第一页里，不补的话摘要显示"未选择智能体"、下拉显示成一个 #id：
// - 智能体 / 知识库：按 ids 一次补取（每类一次请求，不逐个查）；只在 remote 时补 —— 不 remote 说明第一页就是全部，
//   查不到就是已删除，不必再问
// - 工具：节点存的是工具名，没有按名批量取的接口；摘要直接显示工具名不用查，
//   只有选中工具节点、要按参数声明渲染表单时才按名称搜一次
export function useNodeOptions(nodes: FlowNodeType[], selectedToolName?: string) {
  const agents = useOptionSearch<any>(listAgents, (a) => a.id, { errorText: '加载智能体失败' })
  const tools = useOptionSearch<any>(listTools, (t) => t.name, { errorText: '加载工具失败' })
  const kbs = useOptionSearch<any>(listKBs, (k) => k.id, { errorText: '加载知识库失败' })
  const models = useOptionSearch<ModelRow>(listModels, (m) => m.id, { errorText: '加载模型失败' }) // 问题分类节点用；摘要不显示模型名，不进 ready
  const ready = agents.loaded && tools.loaded && kbs.loaded
  const asked = useRef(new Set<string>()) // 补取过的 key：被删掉的对象查不到，不要每次画布变化都再问一遍

  const loadError = agents.error || tools.error || kbs.error || models.error
  useEffect(() => { if (loadError) toast.error(loadError) }, [loadError])

  const { remote: agentsRemote, find: findAgent, remember: rememberAgents } = agents
  const { remote: kbsRemote, find: findKb, remember: rememberKbs } = kbs
  useEffect(() => {
    if (!ready) return
    const missing = (type: string, field: string, find: (id: number) => unknown, prefix: string) => [...new Set(
      nodes.filter((n) => n.data.nodeType === type).map((n) => n.data.config?.[field]).filter((v): v is number => typeof v === 'number'),
    )].filter((id) => !find(id) && !asked.current.has(prefix + id)).slice(0, OPTIONS_PAGE.page_size)
    const fill = (ids: number[], prefix: string, fetch: (params: PageQuery) => Promise<Page<any>>, remember: (items: any[]) => void, what: string) => {
      if (!ids.length) return
      ids.forEach((id) => asked.current.add(prefix + id))
      fetch({ ...OPTIONS_PAGE, ids: ids.join(',') })
        .then((p) => remember(p.items))
        .catch((e) => toast.error(errorText(e, `加载画布引用的${what}失败`)))
    }
    if (agentsRemote) fill(missing('agent', 'agent_id', findAgent, 'a'), 'a', listAgents, rememberAgents, '智能体')
    if (kbsRemote) fill(missing('kb_retrieval', 'kb_id', findKb, 'k'), 'k', listKBs, rememberKbs, '知识库')
  }, [nodes, ready, agentsRemote, findAgent, rememberAgents, kbsRemote, findKb, rememberKbs])

  const { remote: toolsRemote, find: findTool, remember: rememberTools } = tools
  useEffect(() => {
    if (!selectedToolName || !toolsRemote || findTool(selectedToolName) || asked.current.has('t' + selectedToolName)) return
    asked.current.add('t' + selectedToolName)
    // q 是名称模糊匹配：结果里只认同名的那个（工具名唯一）
    listTools({ ...OPTIONS_PAGE, q: selectedToolName.slice(0, 64) })
      .then((p) => rememberTools(p.items.filter((t: any) => t.name === selectedToolName)))
      .catch((e) => toast.error(errorText(e, '加载工具参数声明失败')))
  }, [selectedToolName, toolsRemote, findTool, rememberTools])

  const names = useMemo(() => ({ agents: [...agents.known.values()], kbs: [...kbs.known.values()] }), [agents.known, kbs.known])
  return { ready, agents, tools, kbs, models, names }
}
