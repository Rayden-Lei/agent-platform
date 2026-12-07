import { useState } from 'react'
import { toast } from 'sonner'
import { useNavigate } from 'react-router-dom'
import { createWorkflow, publishWorkflow, updateWorkflow, type WorkflowGraph } from '../../api'
import { errorText } from '../../utils/errors'
import type { PublishState } from './useWorkflowDraft'

interface Args {
  id: string | undefined
  isNew: boolean
  name: string
  description: string
  graph: () => WorkflowGraph // 现取：保存那一刻的画布
  blocked: () => boolean // 有节点配置校验不过时拦下（并把出错节点选中、移进视口）
  testing: boolean
  markSaved: (snapshot: { name: string; description: string; graph: WorkflowGraph }) => void
  setPublishState: (s: PublishState) => void
  /** 读到的 workflows.updated_at：保存时原样回传（乐观锁，docs/15 D-11）。 */
  updatedAt: string | null
  /** 保存 / 发布 / 恢复版本成功后换成服务端给的新 updated_at（否则自己发布完再保存会被自己 409）。 */
  onStamp: (updatedAt: string | null) => void
  /** 收到 409「已被他人修改」时调用：让页面提示并提供"重新加载" */
  onConflict: () => void
}

// 编辑器的保存与发布。从 WorkflowEditor 拆出（2026-11-29，主文件超 300 行），行为不变。
export function useSaveAndPublish({
  id, isNew, name, description, graph, blocked, testing, markSaved, setPublishState,
  updatedAt, onStamp, onConflict,
}: Args) {
  const navigate = useNavigate()
  // 保存中的标记：与「测试运行」互斥。新建模式下每点一次 save 就是一次 POST，
  // 网络稍慢时连点会建出多个同名工作流，用户以为只存了一次（docs/07 第 7 节：请求进行中必须禁用）。
  const [saving, setSaving] = useState(false)
  const [publishing, setPublishing] = useState(false)
  const [showPublish, setShowPublish] = useState(false)

  // 409 = 库里的 updated_at 与我们手里的不一致：有人先保存了。
  // 后一种情况不能当成"保存失败"含糊过去 —— 覆盖他就会静默丢掉他的修改（docs/15 D-11）。
  const isConflict = (e: unknown) => (e as { response?: { status?: number } })?.response?.status === 409

  // 保存：新建走 create，编辑走 update，成功后进详情页；图校验失败的 400 直接提示 detail
  const onSave = async () => {
    if (saving || testing) return  // 请求还在飞：忽略重复点击，避免新建模式建出多个工作流
    if (!name.trim()) { toast.error('请输入工作流名称'); return }
    if (blocked()) return
    // 编辑模式必须带 updated_at：没有它服务端会 422（必填）
    if (!isNew && !updatedAt) { toast.error('缺少工作流版本信息，请重新加载后再保存'); return }
    const g = graph()
    setSaving(true)
    try {
      const saved = isNew
        ? await createWorkflow({ name, description, graph: g })
        : await updateWorkflow(Number(id), { name, description, graph: g, expected_updated_at: updatedAt! })
      markSaved({ name, description, graph: g })
      onStamp(saved.updated_at)
      // 新建出来的是草稿，还没发布；编辑保存后草稿与线上多半已不同 —— 提示词里说清楚，别让人以为已经生效
      if (isNew) toast.success('已保存为草稿。要让定时任务与 API 调用用上它，还需要发布')
      else if (saved.has_unpublished_changes) toast.success('已保存草稿。线上仍是 v' + saved.published_version + '，发布后才生效')
      else toast.success('保存成功')
      navigate(`/workflows/${saved.id}`)
    } catch (e) {
      if (isConflict(e)) { toast.error('已被他人修改，请刷新后再改'); onConflict() } else { toast.error(errorText(e, '保存失败')) }
    } finally { setSaving(false) }
  }

  // 发布：先把未保存的画布存进草稿（不存的话发布会把画布上的改动漏掉，用户以为发的是眼前这张图），
  // 再用草稿发布。新建模式还没有工作流可发，直接提示先保存。
  const onPublish = async (note?: string) => {
    if (saving || publishing) return
    if (isNew) { toast.error('请先保存，再发布'); return }
    if (!name.trim()) { toast.error('请输入工作流名称'); return }
    if (blocked()) return
    if (!updatedAt) { toast.error('缺少工作流版本信息，请重新加载后再发布'); return }
    const g = graph()
    setPublishing(true)
    try {
      const saved = await updateWorkflow(Number(id), { name, description, graph: g, expected_updated_at: updatedAt })
      markSaved({ name, description, graph: g })
      // 保存本身也会改 updated_at：接着发布时要用新的，否则发布完再保存会被自己 409
      onStamp(saved.updated_at)
      const r = await publishWorkflow(Number(id), note)
      setShowPublish(false)
      setPublishState({ publishedVersion: r.published_version, hasUnpublished: r.has_unpublished_changes, draftVersion: r.version })
      // 发布也会改 workflows 行的 updated_at
      onStamp(r.updated_at)
      toast.success(r.publish_result === 'unchanged' ? '草稿与线上一致，无需发布' : `已发布，线上为 v${r.published_version}`)
    } catch (e) {
      if (isConflict(e)) { toast.error('已被他人修改，请刷新后再改'); onConflict() } else { toast.error(errorText(e, '发布失败')) }
      throw e
    } finally { setPublishing(false) }
  }

  return { saving, publishing, showPublish, setShowPublish, onSave, onPublish }
}
