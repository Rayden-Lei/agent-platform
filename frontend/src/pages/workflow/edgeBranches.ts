// 有分支值的连线：来源节点类型 → 可选分支值，与后端 app/workflow/validation.py 的 BRANCH_VALUES 一一对应；
// 问题分类节点的分支值是类别编号，每个节点各不相同，由 classifierBranches 按节点配置现算。
// 每类的第一个值是"没填分支值"时的默认分支。分支值存在连线的 label 上，保存时序列化成 graph 连线的 when。
// 画布上每个分支是节点右侧的一个出口（FlowNode），从哪个出口拉线就是哪个分支；outlet 是出口旁边的文字。
export interface BranchOption { value: string; label: string; outlet: string }
export interface BranchSpec { title: string; hint: string; options: BranchOption[] }

// 可配失败处理（docs/15 WF-10）的动作节点类型：与后端 error_policy.ACTION_NODE_TYPES 一致
export const ACTION_NODE_TYPES = ['agent', 'tool', 'kb_retrieval', 'code', 'http']

const EDGE_BRANCHES: Record<string, BranchSpec> = {
  condition: {
    title: '条件分支',
    hint: '条件成立走「成立」，不成立走「不成立」；没画的分支走到这里流程就结束。',
    options: [{ value: 'true', label: 'true · 条件成立', outlet: '成立' }, { value: 'false', label: 'false · 条件不成立', outlet: '不成立' }],
  },
  loop: {
    title: '循环分支',
    hint: '「循环体」连向要重复执行的节点，「结束」连向循环之后的节点；没画「结束」时循环跑完流程就结束。',
    options: [{ value: 'loop', label: 'loop · 进入循环体', outlet: '循环体' }, { value: 'exit', label: 'exit · 退出循环', outlet: '结束' }],
  },
  human_review: {
    title: '审核分支',
    hint: '只画「通过」时，驳回会终止流程（运行记为已取消）；画了「驳回」则按审核结论二选一。',
    options: [{ value: 'approved', label: 'approved · 通过', outlet: '通过' }, { value: 'rejected', label: 'rejected · 驳回', outlet: '驳回' }],
  },
}

// 配了 on_error=branch 的动作节点：出边分"成功"与"失败分支"两路，成功可以不填（when 为空即普通出边）
const ERROR_BRANCH: BranchSpec = {
  title: '失败分支',
  hint: '「失败」连向失败时要走的节点（必须恰好一条）；「成功」不画则成功后流程结束。',
  options: [{ value: 'ok', label: '成功（不填）', outlet: '成功' }, { value: 'error', label: '失败分支（error）', outlet: '失败' }],
}

// 问题分类节点的类别（docs/15 WF-15）：编号由系统生成，连线认编号，改名字不断线；还没填名字的先叫「类别 n」
export interface QuestionClass { id: string; name?: string; description?: string }
const OTHER_BRANCH = 'other' // 哪个类别都不是时走的分支，每个分类节点自带，与后端 classifier.OTHER 一致

export const newQuestionClass = (): QuestionClass => ({ id: 'class_' + Math.random().toString(36).slice(2, 10) })

function classifierBranches(classes: QuestionClass[]): BranchSpec {
  const options = classes.map((c, i) => ({ value: c.id, name: c.name?.trim() || `类别 ${i + 1}` })).concat({ value: OTHER_BRANCH, name: '其他' })
  return {
    title: '分类分支',
    hint: '归到哪个类别就走哪条线，都不符合时走「其他」；没连线的类别走到这里流程就结束。',
    options: options.map((o) => ({ value: o.value, label: o.name, outlet: o.name })),
  }
}

/** 这个节点有哪组分支（普通节点没有）：分类节点看它声明的类别，配了"失败时走失败分支"的动作节点给成功 / 失败两路，其余按类型查表。 */
export function branchSpec(data: { nodeType: string; config: Record<string, any> } | undefined): BranchSpec | undefined {
  if (!data) return undefined
  if (data.nodeType === 'classifier') return classifierBranches(Array.isArray(data.config.classes) ? data.config.classes : [])
  if (data.config.error_handling?.on_error === 'branch' && ACTION_NODE_TYPES.includes(data.nodeType)) return ERROR_BRANCH
  return EDGE_BRANCHES[data.nodeType]
}

/** 同一个分支只能连一条线，再拉一条就是改连（与后端 _validate_branch_edges / _validate_error_branch_edges 一致）。
 * 例外：审核节点没画驳回时，通过可以连多条。 */
export function isExclusiveBranch(sourceType: string | undefined, when: string, siblings: string[]): boolean {
  if (sourceType === 'human_review' && when === 'approved') return siblings.includes('rejected')
  return true
}
