import { useCallback, useEffect, useRef, useState } from 'react'
import { listConversations, type ConversationRow } from '../api'
import { errorText } from '../utils/errors'

// 会话列表的分页取数（三个对话页 + 手机导航抽屉的"最近对话"共用）：按对话类型 + 对象过滤，支持标题搜索、加载更多与错误重试。
// 列表页的错误必须留在侧栏里（带重试），不能只弹一次 toast —— 接口挂了时用户会以为历史被清空。
const PAGE = 50

interface Options {
  /** 对话类型；不传表示全部类型（手机导航抽屉的最近对话），服务端按更新时间倒序 */
  kind?: 'model' | 'agent' | 'workflow'
  /** 归属对象 id；不传表示该类型的全部会话（模型对话页按当前模型过滤时传） */
  targetId?: number | null
  /** 为假时不请求（对象还没确定，或当前角色没有这个权限） */
  enabled?: boolean
}

export function useConversations({ kind, targetId, enabled = true }: Options) {
  const [conversations, setConversations] = useState<ConversationRow[]>([])
  const [total, setTotal] = useState(0)
  const [q, setQ] = useState<string | undefined>()
  const [page, setPage] = useState(1)
  const [error, setError] = useState<string | null>(null)
  // 启用时首帧就算"加载中"：否则挂载后到 effect 发出请求之间会先渲染一帧空态（"还没有对话"一闪而过）
  const [loading, setLoading] = useState(enabled)

  // 请求序号：连续改搜索词 / 换对象时，先发的请求可能后到，只认最后一次发出的结果（docs/07 第 3 节竞态）
  const seqRef = useRef(0)

  const load = useCallback(async (nextPage = 1, append = false) => {
    if (!enabled) return
    const seq = ++seqRef.current
    setLoading(true)
    try {
      const res = await listConversations({ kind, target_id: targetId ?? undefined, q, page: nextPage, page_size: PAGE })
      if (seq !== seqRef.current) return
      // 按 id 去重：分页数据在两次请求之间发生变化（新建 / 删除会话）时，上一页末几条可能被推到下一页
      setConversations((prev) => {
        if (!append) return res.items
        const seen = new Set(prev.map((c) => c.id))
        return [...prev, ...res.items.filter((c) => !seen.has(c.id))]
      })
      setTotal(res.total)
      setPage(res.page)
      setError(null)
    } catch (e) {
      if (seq !== seqRef.current) return
      setError(errorText(e, '加载会话失败'))
    } finally {
      if (seq === seqRef.current) setLoading(false)
    }
  }, [kind, targetId, q, enabled])

  // 换对象 / 换搜索词都从第 1 页重来；append 只由"加载更多"触发
  useEffect(() => { setPage(1); void load(1) }, [load])

  return {
    conversations, total, q, setQ, error, loading,
    reload: () => load(1),
    loadMore: () => load(page + 1, true),
    /** 就地换掉一行（后台起好标题时用），不重排、不丢已加载的页 */
    replace: (row: ConversationRow) => setConversations((prev) => prev.map((c) => (c.id === row.id ? row : c))),
  }
}
