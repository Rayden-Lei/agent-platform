import { Input } from '@/components/shadcn/input'
import { Label } from '@/components/shadcn/label'
import type { PromptVariable } from '../../api'

// 给模板变量填值：渲染预览与调试台共用。必填且没有默认值的标星；选填不填时占位符会原样留在提示词里，要说清楚
interface Props {
  variables: PromptVariable[]
  values: Record<string, string>
  onChange: (values: Record<string, string>) => void
  idPrefix: string
}

export default function VariableInputs({ variables, values, onChange, idPrefix }: Props) {
  return variables.map((v) => (
    <div key={v.name} className="flex flex-col gap-1.5">
      <Label htmlFor={`${idPrefix}-${v.name}`} className="flex-wrap">
        <span className="font-medium">{v.name}</span>
        {v.required && !v.default && <span className="text-destructive">*</span>}
        {v.description && <span className="text-[12.5px] font-normal text-muted-foreground">（{v.description}）</span>}
      </Label>
      <Input
        id={`${idPrefix}-${v.name}`}
        value={values[v.name] ?? ''}
        placeholder={v.default ? '默认：' + v.default : v.required ? '' : `不填则原样保留 {{${v.name}}}`}
        onChange={(e) => onChange({ ...values, [v.name]: e.target.value })}
      />
    </div>
  ))
}
