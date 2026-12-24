// 把助手回答的 Markdown 转成"能读出来"的纯文本（朗读功能用，docs/15 CH-21）。
// 朗读听的是内容不是排版：星号、竖线、LaTeX 源码读出来只是噪音，代码块逐行念更是听不懂。
// 纯函数、不碰 DOM、不发请求，方便用 node 直接跑样例。
import { CITE_PATTERN } from './citations'

// 行内代码先换成占位符再复原：代码里的 [1]、**、$ 不该被后面的 Markdown 规则改写。
// 用 Unicode 私用区字符包住序号：正常正文里不会出现，也不会被当成空白折叠掉
const inlineCodeToken = (i: number) => `\uE000${i}\uE001`
// Markdown 可以转义的 ASCII 标点：转义符只对这些字符生效（复原时按同一份清单判断）
const MARKDOWN_ESCAPABLE = '\\`*_{}[]()#+-.!>~|'

export function toSpeechText(markdown: string): string {
  if (!markdown) return ''
  const codes: string[] = []
  let text = markdown.replace(/\r\n?/g, '\n')

  // 1. 围栏代码块整段换一句提示：代码读出来是一串符号，没有信息量
  text = text.replace(/^[ \t]*(`{3,}|~{3,})[^\n]*\n[\s\S]*?^[ \t]*\1[^\n]*$/gm, '（代码略）')
  // 流式输出中途可能出现没有收尾的围栏：同样整段略过，不要读半截源码
  text = text.replace(/^[ \t]*(?:`{3,}|~{3,})[^\n]*\n[\s\S]*$/m, '（代码略）')

  // 2. 行内代码保留内容、去掉反引号；先占位，避免其中的符号被后面的强调 / 角标规则吃掉
  text = text.replace(/`([^`\n]+)`/g, (_match, code: string) => {
    codes.push(code)
    return inlineCodeToken(codes.length - 1)
  })

  // 3. 公式整体换成"（公式略）"。必须排在引用角标前：\[1, 2\] 里的 [1, 2] 在角标正则眼里
  //    就是两个引用编号，先去掉公式才不会把 LaTeX 定界符与源码读出来（已知的坑）
  text = text.replace(/\$\$[\s\S]*?\$\$/g, '（公式略）')
  text = text.replace(/\\\[[\s\S]*?\\\]/g, '（公式略）')
  text = text.replace(/\\\([\s\S]*?\\\)/g, '（公式略）')
  // 行内公式按 remark-math 的同一口径收窄：$ 后不能是空白、结束前不能是空白，
  // 否则"$100 到 $200"这类金额会被整段当成公式吞掉
  text = text.replace(/(?<!\\)\$(?![\s$])(?:[^$\n]*[^\s$])?\$(?!\d)/g, '（公式略）')

  // 4. 图片整个删掉（alt 是一串图名，念出来只会打断）；链接只留链接文字
  text = text.replace(/!\[[^\]]*\]\([^)]*\)/g, '')
  text = text.replace(/\[([^\]]*)\]\([^)]*\)/g, '$1')
  // 引用式链接的定义行（[1]: https://…）不是正文，先删掉，否则下面的角标规则只留下一个冒号
  text = text.replace(/^[ \t]*\[[^\]]+\]:[ \t]*\S+.*$/gm, '')

  // 5. 引用角标 [1]、[1, 2] 去掉：它是给眼睛看的出处标记，读出来只是噪音
  text = text.replace(CITE_PATTERN, '')

  // Markdown 转义符（\*、\[ 等）复原成普通字符，别把反斜杠读成"反斜杠"
  text = text.replace(/\\([\s\S])/g, (match, ch: string) => (MARKDOWN_ESCAPABLE.includes(ch) ? ch : match))

  // 6. 块级语法去掉：标题 #、引用 >、列表 - / 1.、任务框 [x]、分割线、HTML 标签
  text = text.replace(/<br\s*\/?>/gi, '\n')
  // 只删像标签的片段（<b>、</div>）：正文里的 a < b > c 是普通比较，不能整段吞掉
  text = text.replace(/<\/?[a-zA-Z][^>\n]*>/g, '')
  text = text.replace(/^[ \t]*#{1,6}[ \t]+/gm, '')
  text = text.replace(/^[ \t]*>[ \t]?/gm, '')
  text = text.replace(/^[ \t]*(?:[-*+]|\d+[.)])[ \t]+/gm, '')
  text = text.replace(/\[[ xX]\](?=\s|$)/g, '')
  text = text.replace(/^[ \t]*(?:(?:-[ \t]*){3,}|(?:\*[ \t]*){3,}|(?:_[ \t]*){3,})$/gm, '')

  // 7. 表格：对齐行（| --- | :---: |）整行去掉，数据行的竖线换成逗号，单元格之间留一个停顿
  text = text
    .split('\n')
    .map((line) => {
      if (!line.includes('|')) return line
      const cells = line.split('|').map((cell) => cell.trim()).filter(Boolean)
      if (cells.length > 0 && cells.every((cell) => /^:?-{3,}:?$/.test(cell))) return ''
      return cells.join('，')
    })
    .join('\n')

  // 8. 强调符号去掉（加粗 / 斜体 / 删除线）。下划线只在整词两侧成对时处理，避免拆坏 snake_case
  text = text.replace(/\*\*([^*\n]+)\*\*/g, '$1')
  text = text.replace(/__([^_\n]+)__/g, '$1')
  text = text.replace(/~~([^~\n]+)~~/g, '$1')
  text = text.replace(/\*([^*\n]+)\*/g, '$1')
  text = text.replace(/(?<![\w])_([^_\n]+)_(?![\w])/g, '$1')

  // 9. 复原行内代码的内容
  text = text.replace(/\uE000(\d+)\uE001/g, (_match, i: string) => codes[Number(i)] ?? '')

  // 10. 连续空格 / 空行压成一个停顿：朗读时换行就是停顿，连续空白没有意义
  text = text.replace(/[ \t\u00a0]+/g, ' ')
  // 去掉角标后常留下"文档 与 ，"这种怪空格：标点两侧的空白一并清掉
  text = text.replace(/ ([，。！？；：、）】》」』…,.!?;:])/g, '$1')
  text = text.replace(/([（【《「『]) /g, '$1')
  text = text.replace(/ ?\n ?/g, '\n')
  text = text.replace(/\n{2,}/g, '\n')
  return text.trim()
}

// 列表里的一行摘要（会话列表的最后一条消息）：在朗读口径上再去掉残缺的记号。
// 摘要由服务端按字数截断，常把 **加粗** 截成只剩前半边，成对匹配去不掉
export const toPreviewText = (markdown: string): string =>
  toSpeechText(markdown).replace(/\*{2,}|_{2,}|~{2,}|`+/g, '').replace(/\s+/g, ' ').trim()
