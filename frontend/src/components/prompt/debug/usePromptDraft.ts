import { useEffect, useMemo, useState } from 'react'
import { toast } from 'sonner'
import { getPromptTemplate, updatePromptTemplate, type PromptTemplateRow } from '../../../api'
import { useAsyncData } from '../../../hooks/useAsyncData'
import { useUnsaved } from '../../../store/unsaved'
import { withNewVariables } from '../../../utils/promptVariables'
import { confirm } from '../../ui/confirm'

// 调试台里正在改的提示词：从模板载入，改动只在页面里，点保存才成为模板的新版本。
// 变量不用单独声明：内容里写了新的 {{名字}} 就自动带上，保存时一并声明
export function usePromptDraft(templateId: number) {
  const detail = useAsyncData(() => getPromptTemplate(templateId), [templateId], { errorText: '加载模板失败' })
  const [base, setBase] = useState<PromptTemplateRow | null>(null)
  const [content, setContent] = useState('')
  const setDirty = useUnsaved((s) => s.setDirty)

  useEffect(() => {
    if (!detail.data) return
    setBase(detail.data)
    setContent(detail.data.content ?? '')
  }, [detail.data])

  const variables = useMemo(() => withNewVariables(content, base?.variables ?? []), [content, base])
  const dirty = !!base && content !== (base.content ?? '')
  useEffect(() => { setDirty(dirty) }, [dirty, setDirty])
  useEffect(() => () => setDirty(false), [setDirty])

  // 保存前先看一眼模板有没有被别人改过：更新接口是整体覆盖，不看就会悄悄盖掉别人的版本。
  // 返回是否真的保存了；失败抛出，由弹窗显示原因
  const save = async (changeNote: string): Promise<boolean> => {
    if (!base) return false
    const latest = await getPromptTemplate(templateId)
    if (latest.version !== base.version) {
      const ok = await confirm({
        title: `模板已经被改到 v${latest.version}`,
        content: `你是从 v${base.version} 开始改的。继续保存会用你的内容生成新版本；对方那一版留在版本历史里，可以随时回滚。`,
        okText: '仍然保存',
      })
      if (!ok) return false
    }
    const saved = await updatePromptTemplate(templateId, {
      name: latest.name, description: latest.description ?? '', content, variables, change_note: changeNote.trim() || undefined,
    })
    setBase(saved)
    toast.success(`已保存为 v${saved.version}，绑定它的智能体同步并发布后才会用到`)
    return true
  }

  return { base, content, setContent, variables, dirty, save, revert: () => setContent(base?.content ?? ''), error: detail.error, reload: detail.reload }
}
