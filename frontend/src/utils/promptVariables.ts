import type { PromptVariable } from '../api'

// 提示词里的 {{变量}}：占位符写法与后端 core/prompt_render 一致，改一边要同步另一边。
const PLACEHOLDER = /\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}/g

export const usedVariables = (content: string) => [...new Set(Array.from(content.matchAll(PLACEHOLDER), (m) => m[1]))]

/** 模板已声明的变量 + 内容里新写的：新写的先按选填带上，保存时一并声明，不用另外去填一张声明表 */
export function withNewVariables(content: string, declared: PromptVariable[]): PromptVariable[] {
  const known = new Set(declared.map((v) => v.name))
  return [...declared, ...usedVariables(content).filter((name) => !known.has(name)).map((name) => ({ name, description: '', required: false, default: null }))]
}

/** 必填、没有默认值、也没填的变量名：后端会拒绝（400），界面上先说清差哪几个 */
export const missingVariables = (variables: PromptVariable[], values: Record<string, string>) =>
  variables.filter((v) => v.required && !v.default && !values[v.name]).map((v) => v.name)
