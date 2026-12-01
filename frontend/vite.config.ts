import { fileURLToPath, URL } from 'node:url'
import { defineConfig, type Plugin } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

// 分享页允许被哪些站点嵌入（docs/15 PB-07；嵌入功能在第 3 批）：空格分隔的来源，如 "https://a.com https://b.com"。
// 只保留形如 scheme://host[:port] 的项，防止把分号、引号、换行写进响应头；为空时分享页与管理台一样只许同源嵌入。
const EMBED_ALLOWED_ORIGINS = (process.env.EMBED_ALLOWED_ORIGINS || '').split(/\s+/).filter((o) => /^https?:\/\/[A-Za-z0-9.-]+(:\d+)?$/.test(o))

// 防点击劫持（docs/15 PB-07）：管理台一律 frame-ancestors 'self'，分享页 /s/* 另放行上面的来源。
// 只挂在 preview（线上就是它）；直接 use 的中间件排在 Vite 内置中间件之前，静态文件与 index.html 回退都带上这个头。
function frameAncestors(): Plugin {
  return {
    name: 'frame-ancestors',
    configurePreviewServer(server) {
      server.middlewares.use((req, res, next) => {
        const allowed = (req.url || '').startsWith('/s/') ? ['\'self\'', ...EMBED_ALLOWED_ORIGINS] : ['\'self\'']
        res.setHeader('Content-Security-Policy', `frame-ancestors ${allowed.join(' ')}`)
        next()
      })
    },
  }
}

// ===== 分块判据（2026-11-29，build.rollupOptions.output.manualChunks 用）=====
// Rollup 的规则：手工块里模块的「未分配依赖」会被并进该块，多个手工块共用的未分配依赖进先处理的那个。
// 所以第三方模块与虚拟模块（\0 开头，如 Vite 的预加载辅助函数）一个都不能留给 Rollup 去猜，否则会出现
// "入口为了一个几十字节的辅助函数静态 import 了 1.4 MB 的图表块"（本次第一版就踩了）。
type ModuleInfo = { isEntry: boolean; importedIds: readonly string[]; importers: readonly string[]; dynamicImporters: readonly string[] }
type ModuleGraph = { getModuleIds: () => IterableIterator<string>; getModuleInfo: (id: string) => ModuleInfo | null }

const isAppModule = (id: string) => !id.startsWith('\0') && !id.includes('node_modules')
const libGroup = (id: string): 'charts' | 'flow' | 'react' | null => {
  if (id.includes('@ant-design/plots') || id.includes('@antv')) return 'charts'
  if (id.includes('@xyflow')) return 'flow'
  // 只认 react / react-dom / scheduler 本身 —— 把 rc-*、@radix-ui 这类「依赖 React 的库」也塞进来就会与 vendor 互依成环（2026-09-06 白屏）
  if (/node_modules\/(react|react-dom|scheduler)\//.test(id)) return 'react'
  return null
}

// 入口经静态 import 可达的全部模块（首屏必然要下载的）。只走 importedIds，不走动态 import（那是按路由懒加载的页面）。
let eagerModules: Set<string> | null = null
function eagerSet(graph: ModuleGraph): Set<string> {
  if (eagerModules) return eagerModules
  const seen = new Set<string>()
  const stack = [...graph.getModuleIds()].filter((id) => graph.getModuleInfo(id)?.isEntry)
  while (stack.length) {
    const id = stack.pop()!
    if (seen.has(id)) continue
    seen.add(id)
    stack.push(...(graph.getModuleInfo(id)?.importedIds ?? []))
  }
  eagerModules = seen
  return seen
}

// 一个懒加载的第三方 / 虚拟模块被谁用：向上沿 importer 找，碰到图表库记 charts、画布库记 flow、业务代码记 app，
// 中间隔着的其它第三方包继续往上找。结果决定它跟哪个块走（见 manualChunks）。
const owners = new Map<string, Set<string>>()
function ownersOf(id: string, graph: ModuleGraph, visiting = new Set<string>()): Set<string> {
  const cached = owners.get(id)
  if (cached) return cached
  const out = new Set<string>()
  if (visiting.has(id)) return out // node_modules 内部的循环引用：这条路不再往上走
  visiting.add(id)
  const info = graph.getModuleInfo(id)
  for (const by of [...(info?.importers ?? []), ...(info?.dynamicImporters ?? [])]) {
    const group = libGroup(by)
    if (group === 'charts' || group === 'flow') out.add(group)
    else if (isAppModule(by)) out.add('app')
    else ownersOf(by, graph, visiting).forEach((o) => out.add(o))
  }
  visiting.delete(id)
  owners.set(id, out)
  return out
}

// 用域名从外网访问时（反向代理、临时隧道等），Vite 的 DNS rebinding 防护会拒绝外部域名
// （"Blocked request. This host ... is not allowed"）。用 VITE_ALLOWED_HOSTS 逗号分隔放行；
// 不配则完全不设该项，保持 Vite 默认（只放行本机与 IP）。
// 线上用 IP 直连，走默认规则即可，不需要配这个。
const ALLOWED_HOSTS = (process.env.VITE_ALLOWED_HOSTS || '').split(',').map((h) => h.trim()).filter(Boolean)

export default defineConfig({
  plugins: [react(), tailwindcss(), frameAncestors()],
  // shadcn 组件的源码里统一用 @/ 前缀引用（@/lib/utils 等），这里补上同一套别名
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  // preview 也要放行：预览模式同样受 DNS rebinding 防护约束，不放行是 "Blocked request"。
  ...(ALLOWED_HOSTS.length ? { preview: { allowedHosts: ALLOWED_HOSTS } } : {}),
  server: {
    host: '0.0.0.0',
    port: 5173,
    ...(ALLOWED_HOSTS.length ? { allowedHosts: ALLOWED_HOSTS } : {}),
    // 只反代 /api/ 前缀（正则）：写成 '/api' 会按前缀把前端路由 /api-keys 也转给后端，刷新页面时看到的是后端 404。
    // vite preview 默认沿用 server.proxy，线上（preview 反代）同样受此影响。
    // 后端地址可用 VITE_API_TARGET 覆盖：本机跑 oMLX 时 8000 被它占用，后端要换到 8001
    proxy: {
      '^/api/': {
        target: process.env.VITE_API_TARGET || 'http://127.0.0.1:8000',
        changeOrigin: true,
        // 来源 IP 由这一跳说了算（docs/15 PB-07）：X-Real-IP 覆写为连接对端，删掉客户端自带的 X-Forwarded-For。
        // 不能只开 xfwd：Vite 内置 http-proxy 是在客户端带来的 X-Forwarded-For 后面追加，而后端（TRUSTED_PROXY_ENABLED 打开时）
        // 先信 X-Real-IP、再取 X-Forwarded-For 首项，客户端自带一个头就能伪造来源，绕过按 IP 的限流、登录尝试次数与 Key 来源白名单。
        // IPv4 客户端在双栈监听下显示为 ::ffff:1.2.3.4，去掉前缀，日志与白名单按普通 IPv4 比对。
        configure: (proxy) => {
          proxy.on('proxyReq', (proxyReq, req) => {
            proxyReq.removeHeader('x-forwarded-for')
            const peer = req.socket.remoteAddress?.replace(/^::ffff:/, '')
            if (peer) proxyReq.setHeader('x-real-ip', peer)
            else proxyReq.removeHeader('x-real-ip')
          })
        },
      },
    },
  },
  build: {
    // 大依赖单独分块：图表库只在挂了图表的页面下载，画布库只在工作流编辑器 / 详情页下载；页面按路由懒加载。
    // 其余第三方包合成一个 vendor。
    //
    // **只拆自带依赖、不与别人共享的库**（图表、画布都是这种）。手写正则把某一片生态
    // （react-markdown / remark / unified 那一族）单独切出去是错的：它的共享依赖（react-jsx-runtime、
    // devlop 等）落在 vendor 里，vendor 又要 import 它的导出，于是 Rollup 报循环分块，
    // 把 markdown 块提升成入口的静态依赖 —— 未登录页也会先下那 165 KB。
    // 这正是 2026-09-06 白屏事故的同型结构（当时是 react 与 antd 互依）。
    //
    // 结论：markdown 那一族不手工命名，由 Rollup 按真实依赖图自行切分；markdown 只在对话/分享页用到，
    // 页面已按路由懒加载，跟着页面走即可。
    //
    // 2026-11-29 起 vendor 只收「入口静态可达」的第三方 / 虚拟模块（首屏真要用的）。此前是"其余第三方包一律进 vendor"，
    // 图表库自己的依赖（html2canvas、lodash、d3 一族、gl-matrix）与 markdown / 公式（katex、micromark 一族）
    // 都因为包名不带 @antv 而进了 vendor，未登录页也要先下 1.39 MB。其余懒加载才用到的按"被谁用"分：
    // 只被图表库用 → charts；只被画布库用 → flow；只被业务页面用 → 交给 Rollup 跟着页面切（没有手工块依赖它，不会被并走）；
    // 图表 / 画布与页面混用 → lazy-shared（不给它命名的话会被并进 charts 或 flow，用到它的页面就得连带下整个图表块）。
    // 不会成环：vendor 只含入口静态可达的模块，它们静态 import 的也必然入口可达，指不到任何懒加载块；
    // 每次改完仍要按 08 第 2.2 节用生产包跑冒烟，并核对入口的静态依赖只有 react / vendor。
    chunkSizeWarningLimit: 1500,
    rollupOptions: {
      output: {
        manualChunks(id, graph) {
          // React 运行时单独一块：所有页面的公共底座，体积稳定、升级频率低，单独成块能长期缓存
          const group = libGroup(id)
          if (group) return group
          if (isAppModule(id)) return undefined
          // 构建期生成、不属于任何包的辅助模块（\0commonjsHelpers.js、\0vite/preload-helper.js 等）也放进 react 块：
          // react 块自己就依赖 commonjs 辅助函数，放进 vendor 会让两块互相 import（实测 Rollup 报
          // "Circular chunk: react -> vendor -> react"），那正是 2026-09-06 白屏的结构。它们不 import 任何东西，放这里不会反向成环
          if (id.startsWith('\0') && !id.includes('node_modules')) return 'react'
          if (eagerSet(graph).has(id)) return 'vendor'
          const by = ownersOf(id, graph)
          if (!by.has('charts') && !by.has('flow')) return undefined
          if (by.size === 1) return by.has('charts') ? 'charts' : 'flow'
          return 'lazy-shared'
        },
      },
    },
  },
})
