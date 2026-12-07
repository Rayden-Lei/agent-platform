import { useCallback } from 'react'
import { toast } from 'sonner'
import {
  batchDeleteConversations, deleteConversation, exportConversation as exportConversationFile,
  updateConversation, type BatchResult, type ConversationRow,
} from '../../api'
import { errorText } from '../../utils/errors'

// 对话页的会话管理动作（docs/15 CH-11）：重命名、置顶、删除、批量删除、导出。
// 逻辑集中在这里，pages/Chat.tsx 只做接线（页面行数上限 300/343，不再往里塞请求与提示）。
interface Options {
  reload: () => void
  /** 删除成功的会话：对话页据此在当前会话被删时清空右侧 */
  onDeleted: (id: number) => void
}

export function useConversationActions({ reload, onDeleted }: Options) {
  const rename = useCallback(async (id: number, title: string) => {
    try {
      await updateConversation(id, { title })
      toast.success('已重命名')
      reload()
      return true
    } catch (e) {
      toast.error(errorText(e, '重命名失败'))
      return false
    }
  }, [reload])

  const togglePin = useCallback((id: number, pinned: boolean) => {
    updateConversation(id, { pinned })
      .then(() => { toast.success(pinned ? '已置顶' : '已取消置顶'); reload() })
      .catch((e) => toast.error(errorText(e, pinned ? '置顶失败' : '取消置顶失败')))
  }, [reload])

  const remove = useCallback(async (id: number) => {
    try {
      await deleteConversation(id)
      onDeleted(id)
      reload()
    } catch (e) {
      toast.error(errorText(e, '删除会话失败'))
    }
  }, [reload, onDeleted])

  const runBatchDelete = useCallback(async (ids: number[]): Promise<BatchResult | void> => {
    try {
      const result = await batchDeleteConversations(ids)
      for (const id of result.succeeded) onDeleted(id)
      if (result.failed.length > 0) {
        // 部分失败必须说明失败了几条，不能只报"已删除"让用户以为全成功
        toast.error(`已删除 ${result.succeeded.length} 条，${result.failed.length} 条失败：${result.failed[0].detail}`)
      } else {
        toast.success(`已删除 ${result.succeeded.length} 条会话`)
      }
      reload()
      return result
    } catch (e) {
      toast.error(errorText(e, '批量删除失败'))
      return undefined
    }
  }, [reload, onDeleted])

  const download = useCallback((conversation: ConversationRow, format: 'markdown' | 'json') => {
    exportConversationFile(conversation.id, format, conversation.title)
      .catch((e) => toast.error(errorText(e, '导出失败')))
  }, [])

  return { rename, togglePin, remove, runBatchDelete, download }
}
