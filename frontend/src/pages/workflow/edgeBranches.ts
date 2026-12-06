// 有分支值的连线：来源节点类型 → 可选分支值，与后端 app/workflow/validation.py 的 BRANCH_VALUES 一一对应。
// 每类的第一个值是"没填分支值"时的默认分支。分支值存在连线的 label 上，保存时序列化成 graph 连线的 when。
export interface BranchOption { value: string; label: string }
interface BranchSpec { title: string; hint: string; options: BranchOption[] }

export const EDGE_BRANCHES: Record<string, BranchSpec> = {
  condition: {
    title: '条件分支',
    hint: '条件成立走 true，不成立走 false；没画的分支走到这里流程就结束。',
    options: [{ value: 'true', label: 'true · 条件成立' }, { value: 'false', label: 'false · 条件不成立' }],
  },
  loop: {
    title: '循环分支',
    hint: 'loop 连向循环体，exit 连向循环结束后的节点；没画 exit 时循环跑完流程就结束。',
    options: [{ value: 'loop', label: 'loop · 进入循环体' }, { value: 'exit', label: 'exit · 退出循环' }],
  },
  human_review: {
    title: '审核分支',
    hint: '只画通过分支时，驳回会终止流程（运行记为已取消）；画了驳回分支则按审核结论二选一。',
    options: [{ value: 'approved', label: 'approved · 通过' }, { value: 'rejected', label: 'rejected · 驳回' }],
  },
}

/** 新连线的分支值：来源节点有分支时，取第一个还没被它其他出边占用的值（没填的出边按默认值算）。
 * 不自动填的话，从条件节点拉出的两条线都按 true 算，保存时才被后端拦下；值都占满或来源节点没有分支时返回 undefined。 */
export function nextBranchLabel(sourceType: string | undefined, sourceId: string, edges: { source: string; label?: unknown }[]): string | undefined {
  const spec = sourceType ? EDGE_BRANCHES[sourceType] : undefined
  if (!spec) return undefined
  const used = new Set(edges.filter((e) => e.source === sourceId).map((e) => (typeof e.label === 'string' && e.label) || spec.options[0].value))
  return spec.options.find((o) => !used.has(o.value))?.value
}
