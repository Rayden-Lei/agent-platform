// 能退回内存的 localStorage。分享页可以嵌进别的网站（docs/15 PB-08），访客的浏览器可能禁止第三方页面用本地存储 ——
// 这时连读 window.localStorage 都会抛错，而登录态在模块加载时就读它，不接住整页就是白屏。
// 退回内存后功能照常，只是刷新页面不记得上次的会话。只给访客页会走到的代码用，管理台直接用 localStorage 即可。
const memory = new Map<string, string>()

export const safeLocalStorage = {
  get(key: string): string | null {
    try { return window.localStorage.getItem(key) } catch { return memory.get(key) ?? null } // 被浏览器禁用：读内存里的
  },
  set(key: string, value: string) {
    try { window.localStorage.setItem(key, value) } catch { memory.set(key, value) } // 被禁用或配额满：只记在这次打开的页面里
  },
  remove(key: string) {
    memory.delete(key)
    try { window.localStorage.removeItem(key) } catch { /* 被禁用时本来就没有存进去，内存那份上一行已删 */ }
  },
}
