import { Label } from '@/components/shadcn/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/shadcn/select'
import { Field, NumberInput, TextArea } from './formControls'

// 动作节点的失败处理（docs/15 WF-10）：重试次数 / 重试间隔 / 超时（仅 HTTP）/ 失败后怎么处理 / 默认输出。
// 与后端 app/workflow/error_policy.py 同一套取值范围；越界由后端保存时拦下，这里只做输入体验。
// 配置写成 config.error_handling；全部是默认值时 collectNodeConfig 不会写这个键（存量图行为不变）。

export interface ErrorHandlingValues {
  retryCount?: number
  retryInterval?: number
  timeoutS?: number
  onError?: string
  defaultOutputStr?: string
}

interface Props {
  nodeType: string
  values: ErrorHandlingValues
  onChange: (patch: Partial<ErrorHandlingValues>) => void
  errorField?: string | null
}

const ON_ERROR = [
  { value: 'fail', label: '终止运行' },
  { value: 'default', label: '使用默认输出' },
  { value: 'branch', label: '走失败分支' },
]

const HINT = 'text-[12px] leading-relaxed text-muted-foreground'

export default function ErrorHandlingFields({ nodeType, values, onChange, errorField }: Props) {
  const onError = values.onError || 'fail'
  return (
    <div className="flex flex-col gap-3 rounded-md border border-border bg-secondary/40 p-2.5">
      <Label className="text-[12.5px]">失败处理</Label>
      <div className="grid grid-cols-2 gap-2">
        <Field label="重试次数">
          <NumberInput value={values.retryCount} min={0} max={5} onChange={(v) => onChange({ retryCount: v })} />
        </Field>
        <Field label="重试间隔(毫秒)">
          <NumberInput value={values.retryInterval} min={0} max={5000} onChange={(v) => onChange({ retryInterval: v })} />
        </Field>
      </div>
      {nodeType === 'http' && (
        <Field label="超时(秒)">
          <NumberInput value={values.timeoutS} min={1} max={600} onChange={(v) => onChange({ timeoutS: v })} />
        </Field>
      )}
      <Field label="失败时">
        <Select value={onError} onValueChange={(v) => onChange({ onError: v })}>
          <SelectTrigger className="h-8 w-full text-[12.5px]"><SelectValue /></SelectTrigger>
          <SelectContent>
            {ON_ERROR.map((o) => <SelectItem key={o.value} value={o.value}>{o.label}</SelectItem>)}
          </SelectContent>
        </Select>
      </Field>
      {onError === 'default' && (
        <Field label="默认输出(JSON)" error={errorField === 'defaultOutputStr'}>
          <TextArea value={values.defaultOutputStr} onChange={(v) => onChange({ defaultOutputStr: v })} rows={3}
            placeholder='失败时当作本节点输出的值，如 {"items": []}' />
        </Field>
      )}
      <p className={`m-0 ${HINT}`}>
        只有超时、连接失败与上游 5xx 会重试（按间隔逐次重试）；业务错误、代码报错不重试。
        {onError === 'branch' && ' 节点右侧会多出「成功」「失败」两个出口，从「失败」拉线到失败时要走的节点；并行分支内的节点不支持。'}
      </p>
    </div>
  )
}
