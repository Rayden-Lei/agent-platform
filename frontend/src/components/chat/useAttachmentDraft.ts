import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { toast } from 'sonner'
import { deleteAttachment, getAttachmentPolicy, uploadAttachment, type AttachmentPolicy, type ChatAttachment } from '../../api'
import { useAsyncData } from '../../hooks/useAsyncData'
import { errorText } from '../../utils/errors'
import { uploadProblem } from '../../utils/uploadCheck'

// 待发送的附件（docs/15 CH-13）：选中就上传、当场解析，发送时只带 id。
// 上传失败的留在原位写明原因（而不是只弹一下就没了），由使用者移除或换一个文件；移除已上传的会同时删掉服务端那份。
export interface DraftAttachment {
  key: string
  name: string
  status: 'uploading' | 'ready' | 'error'
  error?: string
  info?: ChatAttachment
}

export interface AttachmentDraft {
  items: DraftAttachment[]
  policy: AttachmentPolicy | null
  uploading: boolean
  /** 还能再加几个；0 时回形针不可点 */
  room: number
  add: (files: File[]) => void
  remove: (key: string) => void
  /** 发送：取走已就绪的附件并清空草稿（失败的一并丢掉） */
  take: () => ChatAttachment[]
}

export function useAttachmentDraft(agentId: number, enabled: boolean): AttachmentDraft | undefined {
  const [items, setItems] = useState<DraftAttachment[]>([])
  const { data: policy } = useAsyncData(getAttachmentPolicy, [enabled], { auto: enabled })
  // 正在上传的请求：移除时中断；离开页面时全部中断（已传完没发送的由服务端每天清理）
  const inflight = useRef(new Map<string, AbortController>())
  const seq = useRef(0)
  useEffect(() => {
    const running = inflight.current
    return () => running.forEach((c) => c.abort())
  }, [])

  const patch = useCallback((key: string, change: Partial<DraftAttachment>) => {
    setItems((prev) => prev.map((it) => (it.key === key ? { ...it, ...change } : it)))
  }, [])

  const room = Math.max(0, (policy?.max_count ?? 0) - items.length)

  const add = useCallback((files: File[]) => {
    if (!policy || !files.length) return
    if (files.length > room) toast.error(`每条消息最多带 ${policy.max_count} 个文件`)
    const accepted = files.slice(0, room).filter((file) => {
      const problem = uploadProblem(file, policy)
      if (problem) toast.error(problem)
      return !problem
    })
    for (const file of accepted) {
      const key = String(++seq.current)
      const controller = new AbortController()
      inflight.current.set(key, controller)
      setItems((prev) => [...prev, { key, name: file.name, status: 'uploading' }])
      uploadAttachment(agentId, file, controller.signal)
        .then((info) => {
          // 移除与上传完成撞在一起：界面上已经没有它了，服务端那份也不留
          if (controller.signal.aborted) { discard(info.id); return }
          patch(key, { status: 'ready', name: info.name, info })
        })
        .catch((e) => { if (!controller.signal.aborted) patch(key, { status: 'error', error: errorText(e, '上传失败') }) })
        .finally(() => inflight.current.delete(key))
    }
  }, [agentId, patch, policy, room])

  const remove = useCallback((key: string) => {
    inflight.current.get(key)?.abort()
    const item = items.find((it) => it.key === key)
    if (item?.info) discard(item.info.id)
    setItems((prev) => prev.filter((it) => it.key !== key))
  }, [items])

  const take = useCallback(() => {
    const ready = items.flatMap((it) => (it.info ? [it.info] : []))
    setItems([])
    return ready
  }, [items])

  return useMemo(
    () => (enabled ? { items, policy, uploading: items.some((it) => it.status === 'uploading'), room, add, remove, take } : undefined),
    [enabled, items, policy, room, add, remove, take],
  )
}

// 删不掉也不打扰使用者：界面上已经移除，没发送的附件服务端每天都会清理
function discard(id: number) {
  deleteAttachment(id).catch(() => undefined)
}
