import { useCallback, useEffect, useRef, useState } from 'react'
import { useEdgesState, useNodesState } from '@xyflow/react'
import { getWorkflow, type WorkflowGraph } from '../../api'
import { useUnsaved } from '../../store/unsaved'
import { errorText } from '../../utils/errors'
import { buildDetail, degreeOf, paletteOf, toGraph, type FlowEdgeType, type FlowNodeType } from './palette'

const NEW_NAME = '未命名工作流'

export interface PublishState { publishedVersion: number | null; hasUnpublished: boolean; draftVersion: number }

export interface DraftStamp {
  /** 读到的 workflows.updated_at，原样回传给保存接口（乐观锁，docs/15 D-11）。
   *  必须是**原样字符串**：服务端给的是带时区带微秒的时间，重新序列化会丢微秒导致永远 409。 */
  updatedAt: string | null
}

// 编辑器里"正在编辑的那份工作流"：名称 / 描述 / 画布节点与连线、线上版本状态、加载失败原因，
// 以及未保存标记（与最近一次加载 / 保存的基线比较）。从 WorkflowEditor 拆出（2026-11-29，主文件超 300 行）。
// 节点摘要的派生在下方 useNodeDetails：它要等 useNodeOptions 的数据，而 useNodeOptions 又要读这里的节点。
export function useWorkflowDraft(id: string | undefined) {
  const isNew = !id
  const [name, setName] = useState(NEW_NAME)
  const [description, setDescription] = useState('')
  // 显式给出元素类型：不写时空数组会被推成 never[]，之后每个 n.data 都取不到
  const [nodes, setNodes, onNodesChange] = useNodesState<FlowNodeType>([])
  const [edges, setEdges, onEdgesChange] = useEdgesState<FlowEdgeType>([])
  // 发布状态（FR-075）：编辑的是草稿，保存≠发布。头部据此提示「有未发布改动」
  const [publishState, setPublishState] = useState<PublishState>({ publishedVersion: null, hasUnpublished: false, draftVersion: 0 })
  // 服务端的 updated_at（乐观锁用的前置版本）：保存成功 / 发布 / 恢复版本后都要换成新的
  const [stamp, setStamp] = useState<DraftStamp>({ updatedAt: null })
  const [loadError, setLoadError] = useState<string | null>(null)
  const setDirty = useUnsaved((s) => s.setDirty)
  const baseline = useRef<string | null>(null)
  // 重新加载的计数：保存遇到 409（被别人改过）后，用户选择"重新加载"就把它 +1，
  // 触发下面的加载 effect 重跑，把库里的最新草稿拉回来（放弃本地修改）。
  const [reloadKey, setReloadKey] = useState(0)

  useEffect(() => {
    if (isNew) {
      baseline.current = JSON.stringify({ name: NEW_NAME, description: '', graph: toGraph([], []) })
      return
    }
    // 后端 graph → ReactFlow 结构：节点按 type 从 PALETTE 取外观，config 挂在 data 上供配置面板回填；
    // 摘要先留空，由下方派生摘要的 effect 在选项就绪后统一生成
    getWorkflow(Number(id)).then((wf) => {
      setName(wf.name)
      setDescription(wf.description || '')
      const ns: FlowNodeType[] = (wf.graph?.nodes || []).map((n) => (
        { id: n.id, type: 'flow', position: { x: n.position?.x ?? 80, y: n.position?.y ?? 80 }, data: { ...paletteOf(n.type), nodeType: n.type, config: n.config || {}, detail: '' } }
      ))
      // 边 label 对应后端连线的 when 字段（条件分支的值）
      const es: FlowEdgeType[] = (wf.graph?.edges || []).map((e, i) => ({ id: 'e' + i, source: e.from, target: e.to, label: e.when || undefined }))
      setNodes(ns)
      setEdges(es)
      baseline.current = JSON.stringify({ name: wf.name, description: wf.description || '', graph: toGraph(ns, es) })
      setPublishState({ publishedVersion: wf.published_version, hasUnpublished: wf.has_unpublished_changes, draftVersion: wf.version })
      setStamp({ updatedAt: wf.updated_at })
      setLoadError(null)
      // 重新加载后本地内容即库里的内容：清掉未保存标记（用户明确选择了放弃本地修改）
      setDirty(false)
    }).catch((e) => { setLoadError(errorText(e, '加载工作流失败')) })
  }, [id, isNew, setNodes, setEdges, reloadKey, setDirty])

  // 名称 / 描述 / 画布任一变化与基线不同即视为未保存；离开编辑器时清掉标记。
  // 有节点表单校验不过时也算未保存：坏值没写进 config，但离开会丢掉用户正在改的原文
  useEffect(() => {
    if (baseline.current === null) return
    setDirty(JSON.stringify({ name, description, graph: toGraph(nodes, edges) }) !== baseline.current || nodes.some((n) => n.data.configError))
  }, [name, description, nodes, edges, setDirty])
  useEffect(() => () => setDirty(false), [setDirty])

  // 保存 / 发布成功后把当前内容记为新基线
  const markSaved = useCallback((snapshot: { name: string; description: string; graph: WorkflowGraph }) => {
    baseline.current = JSON.stringify(snapshot)
    setDirty(false)
  }, [setDirty])

  // 重新加载草稿：放弃本地修改，把库里的最新一版拉回来（409 冲突后的出路）
  const reload = useCallback(() => setReloadKey((k) => k + 1), [])

  return {
    isNew, name, setName, description, setDescription,
    nodes, setNodes, onNodesChange, edges, setEdges, onEdgesChange,
    publishState, setPublishState, loadError, markSaved, stamp, setStamp, reload,
  }
}

// 节点摘要的派生：智能体名依赖选项数据，并行 / 汇聚的摘要依赖连线数量，任一变化都重算。
// ready 之前只算并行 / 汇聚：选项还没到时智能体节点会先闪一下"未选择智能体"。
// 摘要没变的节点原样返回、全部没变时返回原数组 —— 否则每次连线变化都会换掉全部节点对象，
// 让画布整张重渲染（原来拆成两个 effect 并各自漏写依赖，就是为了躲这个）
export function useNodeDetails(
  setNodes: (update: (prev: FlowNodeType[]) => FlowNodeType[]) => void,
  edges: FlowEdgeType[],
  lookups: { ready: boolean; agents: any[]; tools: any[] },
) {
  const { ready, agents, tools } = lookups
  useEffect(() => {
    setNodes((prev) => {
      let changed = false
      const next = prev.map((n) => {
        const byEdges = n.data.nodeType === 'parallel' || n.data.nodeType === 'join'
        if (!ready && !byEdges) return n
        const detail = buildDetail(n.data.nodeType, n.data.config, agents, tools, degreeOf(n.id, edges))
        if (detail === n.data.detail) return n
        changed = true
        return { ...n, data: { ...n.data, detail } }
      })
      return changed ? next : prev
    })
  }, [ready, agents, tools, edges, setNodes])
}
