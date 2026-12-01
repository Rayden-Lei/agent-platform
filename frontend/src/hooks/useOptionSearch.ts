import { useCallback, useEffect, useRef, useState } from 'react'
import { toast } from 'sonner'
import { OPTIONS_PAGE, type Page, type PageQuery } from '../api'
import { errorText } from '../utils/errors'

type Key = string | number

// 后端名称搜索 q 的长度上限（各列表接口 max_length=64），超出 422；前端截断，不让用户多打几个字就报错
const Q_MAX = 64

// 下拉组件只需要这两项：remote 为真时出搜索框、输入交给 onSearch 去服务端搜，否则组件自己在本地过滤
export interface RemoteSearch { remote: boolean; onSearch: (q: string) => void }

export interface OptionSource<T> {
  items: T[] // 当前列出的：第一页，或服务端搜索结果
  remote: boolean // 总数超过一页：前端只有部分选项，搜索必须走服务端
  loaded: boolean
  error: string | null // 第一页加载失败的原因（搜索失败只弹提示，不进这里）
  onSearch: (q: string) => void
  find: (key: Key | undefined | null) => T | undefined // 在拿到过的全部条目里按 key 查
  known: Map<Key, T>
  remember: (items: T[]) => void // 把别处取到的条目（按 ids 补取的、详情里带回的）记进 known
  reload: () => void
}

// 下拉选项的数据源（docs/09 第 3 节"下拉超过一页改服务端搜索"；对话页的智能体下拉 useAvailableAgents 是同一口径的早期专用版）：
// - 首屏取一页（OPTIONS_PAGE，100 条）；总数超过一页时 remote=true，输入关键字后 300ms 防抖带 q 去服务端搜，
//   请求序号丢弃过期响应，关键字清空回到第一页；不 remote 时搜索交给组件在本地过滤，不发请求
// - known 记下拿到过的所有条目：已选中的项即使不在当前列表里（搜索结果里没有它、或它不在第一页），也能按 key 查到名称
//
// fetchPage / keyOf / params 多半是调用方的内联函数与对象，存进 ref 取最新值、不进 effect 依赖，否则每次渲染都会重新请求。
export function useOptionSearch<T>(
  fetchPage: (params: PageQuery) => Promise<Page<T>>,
  keyOf: (item: T) => Key,
  opts: { params?: PageQuery; errorText: string; enabled?: boolean },
): OptionSource<T> {
  const { errorText: failText, enabled = true } = opts
  const latest = useRef({ fetchPage, keyOf, params: opts.params })
  latest.current = { fetchPage, keyOf, params: opts.params }
  const [firstPage, setFirstPage] = useState<T[]>([])
  const [results, setResults] = useState<T[] | null>(null)
  const [known, setKnown] = useState<Map<Key, T>>(() => new Map())
  const [remote, setRemote] = useState(false)
  const [loaded, setLoaded] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [search, setSearch] = useState('')
  const [attempt, setAttempt] = useState(0)
  const seq = useRef(0)

  const remember = useCallback((items: T[]) => {
    if (!items.length) return
    setKnown((prev) => {
      const next = new Map(prev)
      items.forEach((item) => next.set(latest.current.keyOf(item), item))
      return next
    })
  }, [])

  useEffect(() => {
    if (!enabled) return
    const { fetchPage: fetch, params } = latest.current
    fetch({ ...OPTIONS_PAGE, ...params })
      .then((p) => { setFirstPage(p.items); setRemote(p.total > p.items.length); setError(null); remember(p.items) })
      .catch((e) => setError(errorText(e, failText)))
      .finally(() => setLoaded(true))
  }, [enabled, attempt, failText, remember])

  useEffect(() => {
    if (!remote) return
    const q = search.trim().slice(0, Q_MAX)
    const mine = ++seq.current
    if (!q) { setResults(null); return }
    const handle = setTimeout(() => {
      const { fetchPage: fetch, params } = latest.current
      fetch({ ...OPTIONS_PAGE, ...params, q })
        .then((p) => { if (mine === seq.current) { setResults(p.items); remember(p.items) } })
        .catch((e) => toast.error(errorText(e, '搜索失败')))
    }, 300)
    return () => clearTimeout(handle)
  }, [search, remote, remember])

  const find = useCallback((key: Key | undefined | null) => (key === undefined || key === null ? undefined : known.get(key)), [known])
  const reload = useCallback(() => setAttempt((n) => n + 1), [])

  return { items: results ?? firstPage, remote, loaded, error, onSearch: setSearch, find, known, remember, reload }
}
