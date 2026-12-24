import { useState } from 'react'
import { toast } from 'sonner'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/shadcn/select'
import { listModels, updateModelDefaults, OPTIONS_PAGE, type ModelDefaults, type ModelRef } from '../../api'
import { useAsyncData } from '../../hooks/useAsyncData'
import { DEFAULT_MODEL_ROLES, type DefaultModelRole } from '../../constants/modelCapabilities'
import ErrorState from '../common/ErrorState'
import { errorText } from '../../utils/errors'

// 模型页顶部的"系统默认"（docs/15 RS-02）：默认对话模型（新建智能体预选）与系统任务模型（摘要 / 检索改写）。
// 一行两个下拉，选中即保存（与列表里的启停开关同一口径）：原来是占 130px 高的一整块，还要再点一次"保存"。
// 只有 admin 可改，developer 只读显示；存的模型被删除 / 停用时后端返回 null，这里显示"未设置"。
interface Props {
  defaults: ModelDefaults | null
  loading: boolean
  error: string | null
  canManage: boolean
  onSaved: () => void
}

const NONE = 'none'
const idOf = (ref: ModelRef | null | undefined) => (ref ? ref.id : null)

export default function SystemDefaults({ defaults, loading, error, canManage, onSaved }: Props) {
  const models = useAsyncData(() => listModels({ ...OPTIONS_PAGE, is_enabled: true }), [], { errorText: '加载模型失败' })
  const [saving, setSaving] = useState<DefaultModelRole | null>(null)

  // 选项 = 已启用的模型（第一页）；当前默认值不在第一页时补进去，避免下拉显示空白
  const base = (models.data?.items ?? []).map((m) => ({ id: m.id, name: m.name }))
  const optionsFor = (ref: ModelRef | null | undefined) => (
    ref && !base.some((o) => o.id === ref.id) ? [...base, { id: ref.id, name: ref.name }] : base
  )

  const save = async (role: DefaultModelRole, value: string) => {
    setSaving(role)
    try {
      // 接口是整体覆盖：另一个角色带上当前值，不能漏传成"未设置"
      const ids = { default_chat_model: idOf(defaults?.default_chat_model), system_task_model: idOf(defaults?.system_task_model), [role]: value === NONE ? null : Number(value) }
      await updateModelDefaults({ default_chat_model_id: ids.default_chat_model, system_task_model_id: ids.system_task_model })
      toast.success('默认模型已保存')
      onSaved()
    } catch (e) {
      toast.error(errorText(e, '保存失败'))
    } finally {
      setSaving(null)
    }
  }

  if (error) return <ErrorState compact message={error} onRetry={onSaved} />
  if (models.error) return <ErrorState compact message={models.error} onRetry={() => models.reload()} />

  return (
    <div className="flex flex-wrap items-center gap-x-6 gap-y-2.5 rounded-xl border border-border bg-card px-4 py-2.5 shadow-[var(--shadow-card)]">
      {DEFAULT_MODEL_ROLES.map((role) => {
        const ref = defaults?.[role.key]
        return (
          <div key={role.key} className="flex w-full min-w-0 items-center gap-2 sm:w-auto" title={role.hint}>
            <span className="shrink-0 text-[13px] text-muted-foreground">{role.label}</span>
            {canManage ? (
              // defaults 没取到前不能改：保存是整体覆盖，会把另一个默认值冲掉
              <Select value={ref ? String(ref.id) : NONE} onValueChange={(v) => void save(role.key, v)} disabled={loading || !defaults || saving !== null}>
                <SelectTrigger size="sm" className="h-8 min-w-0 flex-1 text-[13px] sm:w-[200px] sm:flex-none" aria-label={role.label}>
                  <SelectValue placeholder="未设置" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={NONE}>未设置</SelectItem>
                  {optionsFor(ref).map((o) => <SelectItem key={o.id} value={String(o.id)}>{o.name}</SelectItem>)}
                </SelectContent>
              </Select>
            ) : (
              <span className="text-[13px] text-foreground">{loading ? '加载中…' : ref?.name ?? '未设置'}</span>
            )}
          </div>
        )
      })}
      <span className="text-[12px] text-muted-foreground">新建智能体预选前者；对话摘要与检索改写用后者，没设时用智能体自己的模型{canManage ? '' : '。仅管理员可改'}</span>
    </div>
  )
}
