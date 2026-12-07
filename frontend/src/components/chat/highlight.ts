// 代码高亮入口：highlight.js 核心 + 按需注册的常用语言（docs/15 CH-12、D-27）。
// 这个文件只被 CodeBlock 动态 import，Rollup 会把「核心 + 这些语言」整份依赖图切成一个独立的懒加载块，
// 首屏入口块（index-*.js）里不会出现 highlight.js 的代码。所以语言在这里用静态 import：
// 若改成在 CodeBlock 里逐个语言动态 import，会切出十几个碎块，反而多出十几次请求。
import hljs from 'highlight.js/lib/core'
import python from 'highlight.js/lib/languages/python'
import javascript from 'highlight.js/lib/languages/javascript'
import typescript from 'highlight.js/lib/languages/typescript'
import json from 'highlight.js/lib/languages/json'
import bash from 'highlight.js/lib/languages/bash'
import sql from 'highlight.js/lib/languages/sql'
import java from 'highlight.js/lib/languages/java'
import go from 'highlight.js/lib/languages/go'
import yaml from 'highlight.js/lib/languages/yaml'
import xml from 'highlight.js/lib/languages/xml'
import css from 'highlight.js/lib/languages/css'
import markdown from 'highlight.js/lib/languages/markdown'
import diff from 'highlight.js/lib/languages/diff'
import plaintext from 'highlight.js/lib/languages/plaintext'

// 注册名是 highlight.js 的规范名；它自带常用别名（js、ts、sh、yml、html、md、patch 等），
// CodeBlock 里把那几个别名归一到这里。
const LANGUAGES = { python, javascript, typescript, json, bash, sql, java, go, yaml, xml, css, markdown, diff, plaintext }
for (const [name, definition] of Object.entries(LANGUAGES)) hljs.registerLanguage(name, definition)

// 返回高亮后的 HTML（highlight.js 会把原文转义进 span，直接用于 dangerouslySetInnerHTML）。
// 语言没注册、或高亮过程抛错时返回 null，由调用方显示原文 —— 不调用 highlightAuto：
// 它要把全部语言跑一遍，慢且对短代码容易误判（代码块一多就卡住主线程）。
export function highlightCode(code: string, language: string): string | null {
  if (!hljs.getLanguage(language)) return null
  try {
    return hljs.highlight(code, { language, ignoreIllegals: true }).value
  } catch {
    // 高亮失败只影响配色，不能影响内容：退回原文
    return null
  }
}
