import { useState } from 'react'
import { Play } from 'lucide-react'
import { toast } from 'sonner'
import { testWorkflowNode, type NodeTestResult, type RunDetail, type ToolParameters } from '../../../api'
import { Label } from '@/components/shadcn/label'
import JsonView from '../../../components/common/JsonView'
import Notice from '../../../components/common/Notice'
import Button from '../../../components/ui/Button'
import { formatNumber } from '../../../utils/format'
import { errorText } from '../../../utils/errors'
import { formatDuration } from '../../../utils/time'
import { TextArea } from '../formControls'
import { nameOf } from '../graphModel'
import type { FlowNodeType } from '../palette'
import { describeRef } from '../variables'
import { lastLog, nodeOutputs, parseJson, pickPath } from './nodeStates'

// 单独运行一个节点：改完提示词或代码不用把整个流程再跑一遍。输入预填上一次运行时它收到的值，没跑过就自己填。
// 离开整张图，变量引用没有来源可取，所以每个引用都给一个输入框，提交前换成具体值。

export const SINGLE_RUN_TYPES = ['agent', 'tool', 'kb_retrieval', 'code', 'http', 'condition', 'classifier'] // 与后端 engine.SINGLE_RUN_TYPES 一致

const isRef = (v: unknown): v is string => typeof v === 'string' && /^\{\{[^{}]+\}\}$/.test(v.trim())
const asText = (v: unknown) => (v === undefined ? '' : typeof v === 'string' ? v : JSON.stringify(v, null, 2))

function refValue(ref: string, run: RunDetail | null): unknown {
  const [first, ...path] = ref.trim().slice(2, -2).trim().split('.')
  const inputs = run?.input?.inputs as Record<string, unknown> | undefined
  if (first === 'start') return pickPath(inputs, path)
  return pickPath(nodeOutputs(run?.nodes ?? []).get(first), path)
}

interface Props { node: FlowNodeType; nodes: FlowNodeType[]; run: RunDetail | null; toolParams?: ToolParameters }

export default function SingleNodeRun({ node, nodes, run, toolParams }: Props) {
  const args = (node.data.config.args ?? {}) as Record<string, unknown>
  const refArgs = Object.entries(args).filter(([, v]) => isRef(v)) as [string, string][]
  // 工具节点配了参数就不看上游输入
  const takesInput = !(node.data.nodeType === 'tool' && Object.keys(args).length)
  // 只记手填过的，没填的用上次运行的值：面板开着的时候去改了参数引用，这里也跟着变
  const [typedInput, setTypedInput] = useState<string>()
  const [typedArgs, setTypedArgs] = useState<Record<string, string>>({})
  const input = typedInput ?? asText(parseJson(lastLog(run?.nodes ?? [], node.id)?.input))
  const values: Record<string, string> = Object.fromEntries(refArgs.map(([name, ref]) => [name, typedArgs[name] ?? asText(refValue(ref, run))]))
  const [running, setRunning] = useState(false)
  const [result, setResult] = useState<NodeTestResult | null>(null)

  const submit = async () => {
    // 参数声明是文本的原样传，其余按 JSON 理解（3 是数字、true 是布尔）
    const typed = (name: string) => (toolParams?.properties?.[name]?.type === 'string' ? values[name] : parseJson(values[name]))
    const filled = Object.fromEntries(Object.entries(args).map(([name, v]) => [name, isRef(v) ? typed(name) : v]))
    setRunning(true)
    try {
      setResult(await testWorkflowNode({
        id: node.id, type: node.data.nodeType, title: node.data.title,
        config: { ...node.data.config, ...(Object.keys(args).length ? { args: filled } : {}) },
      }, takesInput ? parseJson(input) : null))
    } catch (e) {
      toast.error(errorText(e, '节点没有运行成功'))
    } finally {
      setRunning(false)
    }
  }

  return (
    <div className="flex flex-col gap-2">
      <div className="text-[13px] font-semibold text-foreground">单独运行「{nameOf(node)}」</div>
      {takesInput && (
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="single-input" className="text-[12.5px]">输入</Label>
          <TextArea id="single-input" rows={3} value={input} onChange={setTypedInput} placeholder="文本，或 JSON" />
        </div>
      )}
      {refArgs.map(([name, ref]) => (
        <div key={name} className="flex flex-col gap-1.5">
          <Label htmlFor={`single-${name}`} className="text-[12.5px]">
            {name}<span className="font-normal text-muted-foreground">（{describeRef(ref, nodes)?.text ?? ref}）</span>
          </Label>
          <TextArea id={`single-${name}`} rows={1} value={values[name]} onChange={(v) => setTypedArgs((prev) => ({ ...prev, [name]: v }))} />
        </div>
      ))}
      <Button variant="secondary" size="md" icon={<Play />} disabled={running} onClick={() => void submit()}>{running ? '运行中…' : '只运行这个节点'}</Button>
      {result && (result.status === 'success'
        ? <JsonView title={`输出 · ${formatDuration(result.duration_ms)}${result.token_usage.total_tokens ? ` · ${formatNumber(result.token_usage.total_tokens)} token` : ''}`} value={result.output} maxHeight={200} />
        : <Notice tone="error" title={`节点失败 · ${formatDuration(result.duration_ms)}`}><span className="break-words">{result.error}</span></Notice>)}
    </div>
  )
}
