import client from './client'

// ===== 接口封装层的公共契约 =====
// 所有接口的唯一下游：页面只从 '../api' import，不直接碰 axios。
// 约定一：响应已被 client 拦截器解包成 res.data，下面直接按业务类型收窄。
// 约定二：列表接口统一返回 Page<T> 分页结构（见下），page/page_size 由 usePagedList 传递。

// ===== 分页契约（docs/04-接口设计.md 2.3）=====
export interface Page<T = any> {
  items: T[]
  total: number
  page: number
  page_size: number
}
// 分页查询参数：page/page_size 可选，其余字段（如 status、sort、order、started_from）透传给后端做筛选与排序
export type PageQuery = { page?: number; page_size?: number } & Record<string, string | number | boolean | undefined>

// 拦截器已把响应解包成 res.data，这里只是把类型收窄，避免每个页面各写一遍 as any
export const get = <T = any>(url: string, params?: object) => client.get(url, { params }) as unknown as Promise<T>
// config 用于少数需要单独设超时的接口（如 GitHub 导入要等服务端抓取，默认 30s 可能不够）。
// 不传时行为与以前完全一致。
export const post = <T = any>(url: string, data?: unknown, config?: object) =>
  client.post(url, data, config) as unknown as Promise<T>
export const put = <T = any>(url: string, data?: unknown) => client.put(url, data) as unknown as Promise<T>
export const del = <T = any>(url: string) => client.delete(url) as unknown as Promise<T>

// 下拉选项用：取第一页最多 100 条。可能超过 100 条的下拉用 hooks/useOptionSearch（超过一页自动改带 q 的服务端搜索），见 docs/04 2.3 节
export const OPTIONS_PAGE: PageQuery = { page: 1, page_size: 100 }

// ===== 批量操作契约（docs/04 2.3）：逐条独立执行，永远 200，失败进清单 =====
export interface BatchResult {
  succeeded: number[]
  failed: { id: number; detail: string }[]
}
export const batchAction = (resourcePath: string, ids: number[], action: string) =>
  post<BatchResult>(`${resourcePath}/batch`, { ids, action })

export interface OkResponse { code: number; message: string }

// ===== 服务端导出：下载接口返回的文件 =====
// 与 utils/csv.exportCsv 的分工：exportCsv 只导出页面已拿到的当前页；这里下载服务端按筛选条件生成的完整文件。
// 走同一个 axios 实例（带登录凭证、401 回登录页）；导出可能要扫上万行，超时放宽到 2 分钟。
// 失败时服务端返回的是 JSON 错误体，但 responseType=blob 会把它包成 Blob —— 这里还原成对象，
// 页面照常从 err.response.data.detail 取原因（如"导出超过 10000 行，请缩小筛选范围"）。
export async function downloadFile(url: string, filename: string, params?: object): Promise<void> {
  try {
    const blob = (await client.get(url, { params, responseType: 'blob', timeout: 120000 })) as unknown as Blob
    const href = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = href
    a.download = filename
    a.click()
    URL.revokeObjectURL(href)
  } catch (err: unknown) {
    const response = (err as { response?: { data?: unknown } }).response
    if (response && response.data instanceof Blob) {
      const text = await response.data.text()
      try {
        response.data = JSON.parse(text)
      } catch {
        // 错误体不是 JSON（如网关返回的 HTML）：截一段原文当原因，不让页面显示 [object Blob]
        response.data = { detail: text.slice(0, 200) || '下载失败' }
      }
    }
    throw err
  }
}
