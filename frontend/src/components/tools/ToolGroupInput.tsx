import { Input } from '@/components/shadcn/input'
import { Label } from '@/components/shadcn/label'

// 分组输入框：能从已有分组里选，也能直接写新的。分组只是工具上的一个字段，没有单独的管理页
interface Props { value: string; groups: string[]; onChange: (v: string) => void }

export default function ToolGroupInput({ value, groups, onChange }: Props) {
  return (
    <div className="flex min-w-[180px] flex-1 flex-col gap-1.5">
      <Label htmlFor="tool-group">分组</Label>
      <Input id="tool-group" list="tool-group-options" maxLength={64} autoComplete="off" value={value} onChange={(e) => onChange(e.target.value)} placeholder="可不填，例如：订单系统" />
      <datalist id="tool-group-options">{groups.map((g) => <option key={g} value={g} />)}</datalist>
    </div>
  )
}
