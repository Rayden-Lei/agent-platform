import { Input } from '@/components/shadcn/input'
import { Label } from '@/components/shadcn/label'
import ToolAuthFields from '../ToolAuthFields'
import ToolGroupInput from '../ToolGroupInput'
import type { ImportSettings } from './useOpenApiImport'

// 这次导入共用的设置：服务地址、分组、名称前缀、超时、鉴权，填一次套用到全部工具
interface Props { settings: ImportSettings; groups: string[]; onChange: (patch: Partial<ImportSettings>) => void }

export default function ImportSettingsForm({ settings, groups, onChange }: Props) {
  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-col gap-1.5">
        <Label htmlFor="import-base-url">服务地址</Label>
        <Input id="import-base-url" value={settings.baseUrl} onChange={(e) => onChange({ baseUrl: e.target.value })} placeholder="https://api.example.com/v1" />
        <p className="m-0 text-[12px] text-muted-foreground">接口路径接在它后面；它的域名会自动填进每个工具的目标地址白名单</p>
      </div>
      <div className="flex flex-wrap gap-3">
        <ToolGroupInput value={settings.groupName} groups={groups} onChange={(groupName) => onChange({ groupName })} />
        <div className="flex min-w-[150px] flex-1 flex-col gap-1.5">
          <Label htmlFor="import-prefix">名称前缀</Label>
          <Input id="import-prefix" value={settings.prefix} maxLength={32} onChange={(e) => onChange({ prefix: e.target.value })} placeholder="可不填，例如：order_" />
        </div>
        <div className="flex w-[110px] flex-col gap-1.5">
          <Label htmlFor="import-timeout">超时（秒）</Label>
          <Input id="import-timeout" type="number" min={1} max={300} value={settings.timeout} onChange={(e) => onChange({ timeout: Number(e.target.value) })} />
        </div>
      </div>
      <ToolAuthFields values={settings} onChange={onChange} hasSecret={false} />
    </div>
  )
}
