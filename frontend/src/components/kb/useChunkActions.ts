import { useState } from 'react'
import { toast } from 'sonner'
import { createChunk, deleteChunk, updateChunk, type ChunkRow } from '../../api'
import { errorText } from '../../utils/errors'

// 切片的写操作：新增 / 编辑、启停、删除、批量。成功统一刷新列表（由页面注入 onChanged）。
// 新增 / 编辑的响应里 embedding_degraded 为真时提示语义检索效果变差（向量服务降级成了 hash 向量）。
interface Options { kbId: number; docId: number; onChanged: () => void }

export function useChunkActions({ kbId, docId, onChanged }: Options) {
  const [saving, setSaving] = useState(false)

  // 返回 true 表示已保存（弹窗据此关闭）；失败时 toast 原因并保留弹窗内容
  const save = async (content: string, chunk: ChunkRow | null): Promise<boolean> => {
    setSaving(true)
    try {
      const res = chunk
        ? await updateChunk(kbId, docId, chunk.id, { content })
        : await createChunk(kbId, docId, { content })
      toast.success(chunk ? '切片已更新' : '切片已新增')
      if (res.embedding_degraded) toast.warning('向量服务处于降级模式，这条切片的语义检索效果会变差')
      onChanged()
      return true
    } catch (e) {
      toast.error(errorText(e, chunk ? '保存切片失败' : '新增切片失败'))
      return false
    } finally {
      setSaving(false)
    }
  }

  // EnableSwitch 自己捕获异常并回滚乐观状态，这里只负责请求与成功后的刷新
  const toggle = async (chunk: ChunkRow) => {
    await updateChunk(kbId, docId, chunk.id, { is_enabled: !chunk.is_enabled })
    onChanged()
  }

  const remove = async (chunk: ChunkRow) => {
    try {
      await deleteChunk(kbId, docId, chunk.id)
      toast.success('切片已删除')
      onChanged()
    } catch (e) {
      toast.error(errorText(e, '删除切片失败'))
    }
  }

  // 批量操作走通用的 useBatchAction（页面里），失败时弹结果窗逐条列原因，与其他列表页一致
  return { saving, save, toggle, remove }
}
