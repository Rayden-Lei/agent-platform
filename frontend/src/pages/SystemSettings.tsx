import { useCallback, useEffect, useMemo, useState } from 'react'
import { toast } from 'sonner'
import { RefreshCw, Save, Settings } from 'lucide-react'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/shadcn/tabs'
import { getSystemSettings, updateSystemSettings, type SystemSettingItem, type SystemSettingValue } from '../api'
import { useAsyncData } from '../hooks/useAsyncData'
import { useQueryState } from '../hooks/useQueryState'
import { useAuth } from '../store/auth'
import { useSystemStatusStore } from '../store/systemStatus'
import { useUnsaved } from '../store/unsaved'
import PageHeader from '../components/layout/PageHeader'
import Button from '../components/ui/Button'
import InlineConfirm from '../components/ui/InlineConfirm'
import SettingsPanel, { type Draft } from '../components/system/SettingsPanel'
import SystemStatusTab from '../components/system/SystemStatusTab'
import AlertWebhooksTab from '../components/system/AlertWebhooksTab'
import { errorText } from '../utils/errors'

// 系统参数页（docs/15 OP-16）：三个页签 —— "系统参数"改运行时可调参数（docs/04 4.14），
// "系统状态"把 /system/status 的依赖与降级信息卡片化，"通知"配置群机器人 webhook（OP-11）。
// 当前页签写进 URL（?tab=status / ?tab=notify），默认系统参数。
const TABS: { tab?: string } = { tab: undefined }

export default function SystemSettings() {
  const [query, setQuery] = useQueryState(TABS)
  const role = useAuth((s) => s.user?.role)
  const canEdit = role === 'admin'
  // 群机器人接口仅管理员可调：非管理员不显示"通知"页签，URL 带 ?tab=notify 也退回系统参数
  const tab = query.tab === 'status' ? 'status' : query.tab === 'notify' && canEdit ? 'notify' : 'params'
  const setDirty = useUnsaved((s) => s.setDirty)
  const { data, loading, error, reload } = useAsyncData(getSystemSettings, [], { errorText: '参数加载失败' })
  const [draft, setDraft] = useState<Draft>({})
  const [saving, setSaving] = useState(false)

  // 系统状态只在打开"系统状态"页签时取一次，不订阅轮询（需刷新就点按钮）。
  // 直接读共享 store 而不走 useSystemStatus()，是因为后者总会建立定时器。
  // useSystemStatus() 里的角色门禁在这里由路由守卫兜住：本页只对 admin / developer 开放（constants/nav.tsx）。
  const status = useSystemStatusStore((s) => s.status)
  const statusError = useSystemStatusStore((s) => s.error)
  const refreshStatus = useSystemStatusStore((s) => s.refresh)
  const [statusLoading, setStatusLoading] = useState(false)
  const loadStatus = useCallback(async () => {
    setStatusLoading(true)
    try { await refreshStatus() } finally { setStatusLoading(false) }
  }, [refreshStatus])
  useEffect(() => {
    if (tab === 'status') loadStatus()
  }, [tab, loadStatus])

  // 草稿里只留"和当前生效值不同"的项：改回原值等于没改，保存按钮也该恢复禁用
  const changed = useMemo(() => Object.keys(draft), [draft])
  useEffect(() => { setDirty(changed.length > 0); return () => setDirty(false) }, [changed.length, setDirty])

  const edit = (item: SystemSettingItem, value: SystemSettingValue) => {
    setDraft((prev) => {
      const next = { ...prev }
      const restoring = value === null
      // 文本类（含 secret）的"当前值"在页面上读不到（secret 恒为 null），
      // 因此不能像数字那样用 value === item.value 判断"改回原值"，只能按是否为空串处理：
      // 空串 = 想清除，与恢复默认同义。
      const isText = item.kind === 'str' || item.kind === 'secret'
      if (isText) {
        if (value === '' || value === null) next[item.key] = null
        else next[item.key] = value
        return next
      }
      // 恢复默认：只有当前确实来自库里的覆盖才算改动
      if ((restoring && item.source === 'default') || (!restoring && value === item.value)) delete next[item.key]
      else next[item.key] = value
      return next
    })
  }

  const save = async () => {
    setSaving(true)
    try {
      await updateSystemSettings(draft)
      toast.success('已保存，导入参数对下一篇文档生效，其余几秒内生效')
      setDraft({})
      reload(true)
    } catch (e) { toast.error(errorText(e, '保存失败')) } finally { setSaving(false) }
  }

  const header = (
    <PageHeader
      title={tab === 'params' ? '系统参数' : tab === 'status' ? '系统状态' : '通知'}
      icon={<Settings />}
      description={tab === 'params'
        ? '导入、检索与对话的运行参数，改完立刻生效，不用改配置文件重启后端。模型地址与密钥仍在服务端配置文件里。'
        : tab === 'status'
          ? '当前正在降级的能力、依赖的连通性与调度器注册情况。打开本页签时取一次，需要最新数据点刷新。'
          : '把站内告警同时推送到飞书 / 钉钉 / 企业微信或自定义 Webhook。新告警（含超过静默期重新打开）推送一次，静默期内的重复只累加次数。'}
      extra={tab === 'params' ? (
        <>
          <Button variant="secondary" size="md" icon={<RefreshCw />} disabled={loading} onClick={() => reload()}>
            {loading ? '刷新中…' : '刷新'}
          </Button>
          {canEdit && (
            <InlineConfirm message={`保存 ${changed.length} 项修改？`} onConfirm={save} confirmLabel="保存">
              <Button variant="primary" size="md" icon={<Save />} disabled={changed.length === 0 || saving}>
                保存{changed.length > 0 ? ` (${changed.length})` : ''}
              </Button>
            </InlineConfirm>
          )}
        </>
      ) : tab === 'status' ? (
        <Button variant="secondary" size="md" icon={<RefreshCw />} disabled={statusLoading} onClick={loadStatus}>
          {statusLoading ? '刷新中…' : '刷新'}
        </Button>
      ) : undefined}
    />
  )

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3">
      <div className="shrink-0">{header}</div>
      <Tabs
        value={tab}
        onValueChange={(value) => setQuery({ tab: value === 'params' ? undefined : value })}
        className="flex min-h-0 flex-1 flex-col gap-3"
      >
        <div className="shrink-0">
          <TabsList>
            <TabsTrigger value="params">系统参数</TabsTrigger>
            <TabsTrigger value="status">系统状态</TabsTrigger>
            {canEdit && <TabsTrigger value="notify">通知</TabsTrigger>}
          </TabsList>
        </div>
        {/* 只有页签面板滚动：页头与页签钉死（docs/07 第 1 节） */}
        <TabsContent value="params" className="min-h-0 flex-1 overflow-auto">
          <SettingsPanel
            data={data}
            loading={loading}
            error={error}
            draft={draft}
            canEdit={canEdit}
            onEdit={edit}
            onRetry={() => reload()}
          />
        </TabsContent>
        <TabsContent value="status" className="min-h-0 flex-1 overflow-auto">
          <SystemStatusTab status={status} loading={statusLoading} error={statusError} onRetry={loadStatus} />
        </TabsContent>
        {canEdit && (
          <TabsContent value="notify" className="min-h-0 flex-1 overflow-auto">
            <AlertWebhooksTab />
          </TabsContent>
        )}
      </Tabs>
    </div>
  )
}
