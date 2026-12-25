import { Checkbox } from '@/components/shadcn/checkbox'
import { Input } from '@/components/shadcn/input'
import { Label } from '@/components/shadcn/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/shadcn/select'
import type { ToolAuth, ToolAuthType } from '../../api'

// 鉴权区（docs/15 RS-06）：工具表单与导入接口文档共用。api_key 要选位置与参数名；
// 凭据用密码框，已配置时留空表示沿用（服务端同样校验：选了方式却没有凭据 400）
export interface AuthValues {
  authType: ToolAuthType
  authLocation: 'header' | 'query'
  authName: string
  secret: string
  clearSecret: boolean
}

const AUTH_TYPES: { value: ToolAuthType; label: string }[] = [
  { value: 'none', label: '不需要' }, { value: 'bearer', label: 'Bearer Token（Authorization 头）' },
  { value: 'api_key', label: 'API Key（自定义请求头或查询参数）' }, { value: 'basic', label: 'Basic（用户名:密码）' },
]

export const EMPTY_AUTH: AuthValues = { authType: 'none', authLocation: 'header', authName: '', secret: '', clearSecret: false }

export const authFrom = (auth?: ToolAuth | null): AuthValues => ({
  ...EMPTY_AUTH, authType: auth?.type ?? 'none', authLocation: auth?.location === 'query' ? 'query' : 'header', authName: auth?.name ?? '',
})

export const authPayload = (v: AuthValues): ToolAuth =>
  v.authType === 'api_key' ? { type: v.authType, location: v.authLocation, name: v.authName.trim() } : { type: v.authType }

export function authError(v: AuthValues, hasSecret: boolean): string | null {
  if (v.authType === 'api_key' && !v.authName.trim()) return '请填写参数名'
  if (v.authType !== 'none' && !hasSecret && !v.secret.trim()) return '请填写凭据'
  return null
}

interface Props {
  values: AuthValues
  onChange: (patch: Partial<AuthValues>) => void
  hasSecret: boolean
}

export default function ToolAuthFields({ values, onChange, hasSecret }: Props) {
  return (
    <div className="flex flex-col gap-3 rounded-lg border border-border px-3 py-3">
      <div className="flex flex-col gap-1.5">
        <Label htmlFor="tool-auth-type">鉴权</Label>
        <Select value={values.authType} onValueChange={(v) => onChange({ authType: v as ToolAuthType })}>
          <SelectTrigger id="tool-auth-type" className="w-full"><SelectValue /></SelectTrigger>
          <SelectContent>
            {AUTH_TYPES.map((o) => <SelectItem key={o.value} value={o.value}>{o.label}</SelectItem>)}
          </SelectContent>
        </Select>
      </div>

      {values.authType !== 'none' && (
        <>
          {values.authType === 'api_key' && (
            <div className="flex gap-3">
              <div className="flex w-[140px] flex-col gap-1.5">
                <Label htmlFor="tool-auth-location">位置</Label>
                <Select value={values.authLocation} onValueChange={(v) => onChange({ authLocation: v as 'header' | 'query' })}>
                  <SelectTrigger id="tool-auth-location" className="w-full"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    <SelectItem value="header">请求头</SelectItem>
                    <SelectItem value="query">查询参数</SelectItem>
                  </SelectContent>
                </Select>
              </div>
              <div className="flex flex-1 flex-col gap-1.5">
                <Label htmlFor="tool-auth-name">参数名</Label>
                <Input id="tool-auth-name" value={values.authName} onChange={(e) => onChange({ authName: e.target.value })} placeholder="X-API-Key" />
              </div>
            </div>
          )}

          <div className="flex flex-col gap-1.5">
            <Label htmlFor="tool-secret">凭据</Label>
            <Input
              id="tool-secret"
              type="password"
              autoComplete="new-password"
              value={values.secret}
              onChange={(e) => onChange({ secret: e.target.value })}
              placeholder={hasSecret ? '已配置，留空不修改' : values.authType === 'basic' ? '用户名:密码' : '粘贴 Token / Key'}
            />
            <p className="m-0 text-[12px] text-muted-foreground">加密保存，之后任何页面与接口都不回显；调用时按上面的方式带上</p>
          </div>

          {hasSecret && (
            <div className="flex items-center gap-2">
              <Checkbox id="tool-clear-secret" checked={values.clearSecret} onCheckedChange={(v) => onChange({ clearSecret: v === true })} />
              <Label htmlFor="tool-clear-secret" className="text-[13px] font-normal">清除已保存的凭据</Label>
            </div>
          )}
        </>
      )}
    </div>
  )
}
