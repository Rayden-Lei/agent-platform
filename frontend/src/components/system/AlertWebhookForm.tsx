import { useEffect, useState } from 'react'
import { toast } from 'sonner'
import { Input } from '@/components/shadcn/input'
import { Label } from '@/components/shadcn/label'
import { Checkbox } from '@/components/shadcn/checkbox'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/shadcn/select'
import { Switch } from '@/components/shadcn/switch'
import {
  createAlertWebhook, updateAlertWebhook,
  type AlertWebhookKind, type AlertSeverity, type AlertWebhookRow,
} from '../../api'
import Modal from '../ui/Modal'
import Button from '../ui/Button'
import { errorText } from '../../utils/errors'

// 群机器人新建 / 编辑弹窗（docs/15 OP-11）：7 个字段，结构简单，用弹窗而不是抽屉。
// 编辑时地址与密钥输入框留空 = 不修改（服务端分别按"未传"处理）；密钥另给"清除密钥"勾选，
// 因为空串在服务端语义是"清除"，不能让"留空"同时表示两种意思。
interface Props { open: boolean; editing: AlertWebhookRow | null; onClose: () => void; onSaved: () => void }

interface FormValues {
  kind: AlertWebhookKind
  name: string
  url: string
  secret: string
  min_severity: AlertSeverity
  is_enabled: boolean
  clear_secret: boolean
}

const EMPTY: FormValues = {
  kind: 'feishu', name: '', url: '', secret: '', min_severity: 'warning', is_enabled: true, clear_secret: false,
}
const KIND_OPTIONS: { value: AlertWebhookKind; label: string }[] = [
  { value: 'feishu', label: '飞书' },
  { value: 'dingtalk', label: '钉钉' },
  { value: 'wecom', label: '企业微信' },
  { value: 'generic', label: '通用 Webhook' },
]
const SEVERITY_OPTIONS: { value: AlertSeverity; label: string }[] = [
  { value: 'error', label: '错误' },
  { value: 'warning', label: '警告' },
  { value: 'info', label: '提示' },
]
const HTTPS = /^https:\/\/[^\s/]+/i

export default function AlertWebhookForm({ open, editing, onClose, onSaved }: Props) {
  const [values, setValues] = useState<FormValues>(EMPTY)
  const [submitting, setSubmitting] = useState(false)
  const [fieldErrors, setFieldErrors] = useState<{ name?: string; url?: string }>({})

  useEffect(() => {
    if (!open) return
    setFieldErrors({})
    // 编辑态不回填 url / secret：服务端本来就不下发明文，留空表示"不修改"
    setValues(editing
      ? {
          kind: editing.kind, name: editing.name, url: '', secret: '',
          min_severity: editing.min_severity, is_enabled: editing.is_enabled, clear_secret: false,
        }
      : EMPTY)
  }, [open, editing])

  const set = <K extends keyof FormValues>(key: K, v: FormValues[K]) => setValues((s) => ({ ...s, [key]: v }))

  const validate = (): boolean => {
    const next: { name?: string; url?: string } = {}
    if (!values.name.trim()) next.name = '请输入名称'
    else if (values.name.trim().length > 64) next.name = '名称最多 64 个字符'
    if (!editing && !values.url.trim()) next.url = '请输入 webhook 地址'
    else if (values.url.trim() && !HTTPS.test(values.url.trim())) next.url = '必须是 https:// 开头的完整地址'
    setFieldErrors(next)
    return Object.keys(next).length === 0
  }

  const onSubmit = async () => {
    if (!validate()) return
    setSubmitting(true)
    try {
      const common = {
        name: values.name.trim(), kind: values.kind,
        min_severity: values.min_severity, is_enabled: values.is_enabled,
      }
      if (editing) {
        const payload: Parameters<typeof updateAlertWebhook>[1] = { ...common }
        const url = values.url.trim()
        if (url) payload.url = url
        // 密钥三态：留空 = 不修改（字段不传）；勾选清除 = 传 ""；填了 = 替换
        if (values.kind !== 'wecom') {
          if (values.clear_secret) payload.secret = ''
          else if (values.secret) payload.secret = values.secret
        }
        await updateAlertWebhook(editing.id, payload)
        toast.success('已保存')
      } else {
        await createAlertWebhook({
          ...common, url: values.url.trim(),
          // 企业微信群机器人没有签名，不提交密钥
          secret: values.kind === 'wecom' ? null : (values.secret || null),
        })
        toast.success('创建成功')
      }
      onSaved()
      onClose()
    } catch (e) {
      toast.error(errorText(e, '保存失败'))
    } finally {
      setSubmitting(false)
    }
  }

  const secretApplicable = values.kind !== 'wecom'
  const secretHint = editing?.has_secret
    ? '已设置，留空不修改'
    : '可选：飞书 / 钉钉 / 通用 Webhook 的签名密钥'

  return (
    <Modal
      open={open}
      title={editing ? `编辑群机器人：${editing.name}` : '新建群机器人'}
      onClose={onClose}
      footer={
        <>
          <Button variant="ghost" size="md" onClick={onClose}>取消</Button>
          <Button variant="primary" size="md" disabled={submitting} onClick={onSubmit}>
            {submitting ? '保存中…' : '保存'}
          </Button>
        </>
      }
    >
      <form className="flex flex-col gap-3.5" onSubmit={(e) => { e.preventDefault(); onSubmit() }}>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="webhook-kind">类型</Label>
          <Select value={values.kind} onValueChange={(v) => set('kind', v as AlertWebhookKind)}>
            <SelectTrigger id="webhook-kind" className="w-full"><SelectValue /></SelectTrigger>
            <SelectContent>
              {KIND_OPTIONS.map((o) => <SelectItem key={o.value} value={o.value}>{o.label}</SelectItem>)}
            </SelectContent>
          </Select>
          <p className="m-0 text-[12px] text-muted-foreground">
            各平台的报文与签名不同，选错会让消息被对方拒绝（接口会返回平台业务错误码）。
          </p>
        </div>

        <div className="flex flex-col gap-1.5">
          <Label htmlFor="webhook-name">名称</Label>
          <Input
            id="webhook-name" value={values.name} maxLength={64}
            aria-invalid={!!fieldErrors.name}
            onChange={(e) => set('name', e.target.value)}
          />
          {fieldErrors.name && <p className="m-0 text-[12px] text-destructive">{fieldErrors.name}</p>}
        </div>

        <div className="flex flex-col gap-1.5">
          <Label htmlFor="webhook-url">地址</Label>
          <Input
            id="webhook-url" value={values.url} maxLength={1024}
            placeholder={editing ? '已设置，留空不修改' : 'https://…（机器人 webhook 完整地址）'}
            aria-invalid={!!fieldErrors.url}
            onChange={(e) => set('url', e.target.value)}
          />
          {fieldErrors.url
            ? <p className="m-0 text-[12px] text-destructive">{fieldErrors.url}</p>
            : <p className="m-0 text-[12px] text-muted-foreground">
                地址本身含凭据（钉钉 access_token、企业微信 key），保存后只显示主机与末 4 位。
              </p>}
        </div>

        {secretApplicable && (
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="webhook-secret">签名密钥</Label>
            <Input
              id="webhook-secret" type="password" value={values.secret} maxLength={256}
              placeholder={secretHint}
              disabled={values.clear_secret}
              onChange={(e) => set('secret', e.target.value)}
            />
            {editing?.has_secret && (
              <label className="flex items-center gap-2 text-[12.5px]" style={{ color: 'var(--fg-muted)' }}>
                <Checkbox
                  checked={values.clear_secret}
                  onCheckedChange={(v) => { set('clear_secret', v === true); if (v === true) set('secret', '') }}
                />
                清除密钥（保存后这个 webhook 不再带签名）
              </label>
            )}
            <p className="m-0 text-[12px] text-muted-foreground">
              钉钉加签、飞书签名校验、通用 Webhook 的 HMAC 都填这里；不需要签名可留空。
            </p>
          </div>
        )}

        {values.kind === 'wecom' && (
          <p className="m-0 text-[12px] text-muted-foreground">
            企业微信群机器人没有签名机制，不需要填密钥{editing?.has_secret ? '；保存时会清除已有密钥' : ''}。
          </p>
        )}

        <div className="flex flex-col gap-1.5">
          <Label htmlFor="webhook-severity">最低推送级别</Label>
          <Select value={values.min_severity} onValueChange={(v) => set('min_severity', v as AlertSeverity)}>
            <SelectTrigger id="webhook-severity" className="w-full"><SelectValue /></SelectTrigger>
            <SelectContent>
              {SEVERITY_OPTIONS.map((o) => <SelectItem key={o.value} value={o.value}>{o.label}</SelectItem>)}
            </SelectContent>
          </Select>
          <p className="m-0 text-[12px] text-muted-foreground">
            只推送不低于该级别的告警（错误 &gt; 警告 &gt; 提示）；选「警告」时 info 类提示不会打扰群里。
          </p>
        </div>

        <label className="flex items-center gap-2.5 text-[13.5px]">
          <Switch id="webhook-enabled" checked={values.is_enabled} onCheckedChange={(v) => set('is_enabled', v)} />
          启用（关闭后新告警不推送到这里）
        </label>
      </form>
    </Modal>
  )
}
