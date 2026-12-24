// 网站嵌入的悬浮气泡（docs/15 PB-08）。用法：
//   <script src="https://平台地址/embed.js" data-code="分享链接里的编号" data-title="智能助手" defer></script>
// 可选：data-position="left"（默认右下角）、data-color="#0f766e"（按钮颜色）。
//
// 直接发给第三方网站运行，所以：不依赖任何库、不经构建；全部放在 shadow DOM 里，不往宿主页面加全局样式，也不受它的样式影响；
// 样式只经 element.style 设置，宿主开了严格 CSP 也不会被拦。对话页到第一次点开才加载。
;(function () {
  var script = document.currentScript
  var code = script && script.getAttribute('data-code')
  if (!code) { console.error('[agent-embed] script 标签缺少 data-code'); return }
  var id = 'agent-embed-' + code
  var base = new URL(script.src).origin
  var title = script.getAttribute('data-title') || '智能助手'
  var side = script.getAttribute('data-position') === 'left' ? 'left' : 'right'
  var color = script.getAttribute('data-color')
  if (!color || !CSS.supports('color', color)) color = '#4f46e5'

  var frame = null
  var opened = false
  var closable = false // 对话页自己的关闭按钮出来了没有
  var button, root
  var phone = window.matchMedia('(max-width: 640px)')

  function icon(d) {
    var ns = 'http://www.w3.org/2000/svg'
    var svg = document.createElementNS(ns, 'svg')
    var path = document.createElementNS(ns, 'path')
    var attrs = { width: 24, height: 24, viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor', 'stroke-width': 2, 'stroke-linecap': 'round', 'stroke-linejoin': 'round', 'aria-hidden': 'true' }
    for (var k in attrs) svg.setAttribute(k, attrs[k])
    path.setAttribute('d', d)
    svg.appendChild(path)
    return svg
  }

  function layout() {
    if (frame) {
      frame.style.cssText = 'position:fixed;border:0;box-sizing:border-box;background:#fff;color-scheme:normal;' + (phone.matches
        ? 'inset:0;width:100%;height:100%;padding:env(safe-area-inset-top,0px) 0 env(safe-area-inset-bottom,0px)'
        : side + ':20px;bottom:88px;width:380px;height:min(640px,calc(100vh - 108px));border-radius:16px;box-shadow:0 12px 40px rgba(15,23,42,.22)')
      frame.style.display = opened ? 'block' : 'none'
    }
    // 手机上对话铺满全屏：页面里有关闭按钮就收起气泡；还没有（加载中、要输密码、被浏览器拦下）时留着，保证关得掉
    button.style.display = opened && phone.matches && closable ? 'none' : 'flex'
    button.setAttribute('aria-label', (opened ? '关闭' : '打开') + title)
    button.setAttribute('aria-expanded', String(opened))
    button.replaceChildren(icon(opened ? 'M18 6 6 18M6 6l12 12' : 'M21 11.5a8.4 8.4 0 0 1-12.3 7.5L3 21l2-5.7A8.4 8.4 0 1 1 21 11.5Z'))
  }

  function toggle(next) {
    if (next === opened) return
    opened = next
    if (opened && !frame) {
      frame = document.createElement('iframe')
      frame.title = title
      frame.allow = 'clipboard-write'
      frame.src = base + '/s/' + encodeURIComponent(code) + '?embed=bubble'
      root.insertBefore(frame, button)
    }
    layout()
    if (opened) {
      if (!window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
        frame.animate([{ opacity: 0, transform: 'translateY(12px)' }, { opacity: 1, transform: 'none' }], { duration: 180, easing: 'cubic-bezier(.2,.8,.2,1)' })
      }
      frame.focus()
    } else button.focus()
  }

  function mount() {
    if (document.getElementById(id)) return // 同一段代码贴了两次，或单页应用重复执行
    var host = document.createElement('div')
    host.id = id
    host.style.cssText = 'all:initial;position:fixed;z-index:2147483000'
    root = host.attachShadow({ mode: 'open' })
    button = document.createElement('button')
    button.type = 'button'
    button.style.cssText = 'position:fixed;' + side + ':20px;bottom:calc(20px + env(safe-area-inset-bottom,0px));width:56px;height:56px;padding:0;border:0;'
      + 'border-radius:50%;align-items:center;justify-content:center;cursor:pointer;color:#fff;box-shadow:0 6px 20px rgba(15,23,42,.28)'
    button.style.background = color
    button.addEventListener('click', function () { toggle(!opened) })
    root.appendChild(button)
    layout()
    document.body.appendChild(host)
    phone.addEventListener('change', layout)
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape') toggle(false) })
    window.addEventListener('message', function (e) {
      if (!frame || e.source !== frame.contentWindow || e.origin !== base || !e.data || e.data.source !== 'agent-embed') return
      if (e.data.type === 'close') toggle(false)
      if (e.data.type === 'closable') { closable = e.data.value === true; layout() }
    })
  }

  if (document.body) mount()
  else document.addEventListener('DOMContentLoaded', mount)
})()
