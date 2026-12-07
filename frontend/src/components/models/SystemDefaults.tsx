import { useEffect, useState } from 'react'
import { toast } from 'sonner'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/shadcn/select'
import { listModels, updateModelDefaults, OPTIONS_PAGE, type ModelDefaults, type ModelRef } from '../../api'
import { useAsyncData } from '../../hooks/useAsyncData'
import { DEFAULT_MODEL_ROLES, type DefaultModelRole } from '../../constants/modelCapabilities'
import Button from '../ui/Button'
import ErrorState from '../common/ErrorState'
import { errorText } from '../../utils/errors'

// 模型页顶部的"系统默认"区（docs/15 RS-02）：默认对话模型（新建智能体预选）与系统任务模型（摘要 / 检索改写）。
// 只有 admin 可改，developer 只读显示；存的模型被删除 / 停用时后端返回 null，这里显示"未设置"。
interface Props {
  defaults: ModelDefaults | null
  loading: boolean
  error: string | null
  canManage: boolean
  onSaved: () => void
}

const NONE = 'none'

export default function SystemDefaults({ defaults, loading, error, canManage, onSaved }: Props) {
  const models = useAsyncData(() => listModels({ ...OPTIONS_PAGE, is_enabled: true }), [], { errorText: '加载模型失败' })
  const [selected, setSelected] = useState<Record<DefaultModelRole, string>>({ default_chat_model: NONE, system_task_model: NONE })
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    setSelected({
      default_chat_model: defaults?.default_chat_model ? String(defaults.default_chat_model.id) : NONE,
      system_task_model: defaults?.system_task_model ? String(defaults.system_task_model.id) : NONE,
    })
  }, [defaults])

  // 选项 = 已启用的模型（第一页）；当前默认值不在第一页时补进去，避免下拉显示空白
  const base = (models.data?.items ?? []).map((m) => ({ id: m.id, name: m.name }))
  const optionsFor = (ref: ModelRef | null | undefined) => (
    ref && !base.some((o) => o.id === ref.id) ? [...base, { id: ref.id, name: ref.name }] : base
  )

  const onSave = async () => {
    setSaving(true)
    try {
      await updateModelDefaults({
        default_chat_model_id: selected.default_chat_model === NONE ? null : Number(selected.default_chat_model),
        system_task_model_id: selected.system_task_model === NONE ? null : Number(selected.system_task_model),
      })
      toast.success('默认模型已保存')
      onSaved()
    } catch (e) {
      toast.error(errorText(e, '保存失败'))
    } finally {
      setSaving(false)
    }
  }

  const currentName = (role: DefaultModelRole): string => {
    const ref = role === 'default_chat_model' ? defaults?.default_chat_model : defaults?.system_task_model
    return ref?.name ?? '未设置'
  }

  return (
    <div className="rounded-xl border border-border bg-card px-4 py-3">
      <div className="mb-2.5 flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <h3 className="m-0 text-[13px] font-medium text-foreground">系统默认</h3>
          <p className="m-0 mt-0.5 text-[12px] text-muted-foreground">新建智能体预选默认对话模型；对话摘要与检索改写走系统任务模型，未配置时用智能体自己的模型。</p>
        </div>
        {canManage && (
          <Button size="sm" variant="primary" disabled={saving || loading || !!error} onClick={onSave}>
            {saving ? '保存中…' : '保存'}
          </Button>
        )}
      </div>

      {error && <div className="mb-2.5"><ErrorState compact message={error} onRetry={onSaved} /></div>}
      {models.error && <div className="mb-2.5"><ErrorState compact message={models.error} onRetry={() => models.reload()} /></div>}

      <div className="flex flex-col gap-3 sm:flex-row">
        {DEFAULT_MODEL_ROLES.map((role) => (
          <div key={role.key} className="flex min-w-0 flex-1 flex-col gap-1.5">
            <span className="text-[12.5px] text-muted-foreground" title={role.hint}>{role.label}</span>
            {canManage ? (
              <Select
                value={selected[role.key]}
                onValueChange={(v) => setSelected((s) => ({ ...s, [role.key]: v }))}
                disabled={loading}
              >
                <SelectTrigger size="sm" className="h-8 w-full text-[13px]" aria-label={role.label}>
                  <SelectValue placeholder="未设置" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={NONE}>未设置（用智能体自己的模型）</SelectItem>
                  {optionsFor(role.key === 'default_chat_model' ? defaults?.default_chat_model : defaults?.system_task_model)
                    .map((o) => <SelectItem key={o.id} value={String(o.id)}>{o.name}</SelectItem>)}
                </SelectContent>
              </Select>
            ) : (
              <span className="text-[13px] text-foreground">{loading ? '加载中…' : currentName(role.key)}</span>
            )}
          </div>
        ))}
      </div>
      {!canManage && <p className="m-0 mt-2 text-[12px] text-muted-foreground">仅管理员可修改系统默认模型。</p>}
    </div>
  )
}
