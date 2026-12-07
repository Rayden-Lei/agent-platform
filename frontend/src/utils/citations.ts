// 回答正文里的引用角标：匹配 [1]、[2]、[1, 2]，但不匹配 markdown 链接 [text](url)。
// 从 AnswerMarkdown.tsx 挪到这里（2026-12-07）：正文渲染（转成可悬浮角标）与朗读（去掉角标再读）
// 必须用同一个口径，各写一份迟早出现"页面上去掉了、朗读里还在念编号"。
//
// 带 g 标志的正则会在 String.replace / matchAll 内部维护 lastIndex：
// 只许用于 replace / matchAll（这两者每次进入都会自己重置），不要用 .test / .exec 判断 ——
// 上一次匹配的位置会带过来，同一个字符串第二次判断可能返回 false。
export const CITE_PATTERN = /(?<!\])\[(\d+(?:\s*,\s*\d+)*)\](?!\()/g
