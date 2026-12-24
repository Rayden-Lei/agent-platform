import { useState } from 'react'
import { toast } from 'sonner'
import { Pencil, Plus, Send, Trash2 } from 'lucide-react'
import { useAsyncData } from '../../hooks/useAsyncData'
import {
  deleteAlertWebhook, listAlertWebhooks, testAlertWebhook, updateAlertWebhook,
  type AlertWebhookKind, type AlertWebhookRow, type AlertWebhookStatus,
} from '../../api'
import { errorText } from '../../utils/errors'
import EmptyState from '../common/EmptyState'
import EnableSwitch from '../common/EnableSwitch'
import StatusTag from '../common/StatusTag'
import TimeCell from '../common/TimeCell'
import DataTable, { type DataColumn } from '../table/DataTable'
import RowActions from '../table/RowActions'
import Badge from '../ui/Badge'
import Button from '../ui/Button'
import { confirm } from '../ui/confirm'
import AlertWebhookForm from './AlertWebhookForm'

// 系统设置 →「通知」页签（docs/15 OP-11）：群机器人 webhook 的列表、启停、测试、编辑、删除。
// 列表最多 10 条，不需要分页条；地址只显示 url_masked（URL 里可能就是 access_token，明文永不下发）。
// 展示组件自己取数：页签里没有独立的页面骨架，三态由 DataTable 统一处理。
const KIND_LABEL: Record<AlertWebhookKind, string> = {
  feishu: '飞书', dingtalk: '钉钉', wecom: '企业微信', generic: '通用 Webhook',
}
const STATUS_META: Record<AlertWebhookStatus, { label: string; tone: string }> = {
  ok: { label: '成功', tone: 'success' },
  failed: { label: '失败', tone: 'danger' },
  skipped: { label: '已跳过', tone: 'warning' },
}
const MAX_WEBHOOKS = 10

export default function AlertWebhooksTab() {
  const { data, loading, error, reload } = useAsyncData(
    () => listAlertWebhooks({ page: 1, page_size: MAX_WEBHOOKS }),
    [],
    { errorText: 'webhook 加载失败' },
  )
  const [formOpen, setFormOpen] = useState(false)
  const [editing, setEditing] = useState<AlertWebhookRow | null>(null)
  const [testingId, setTestingId] = useState<number | null>(null)
  const rows = data?.items ?? []
  const atLimit = rows.length >= MAX_WEBHOOKS

  const openCreate = () => { setEditing(null); setFormOpen(true) }
  const openEdit = (row: AlertWebhookRow) => { setEditing(row); setFormOpen(true) }
  const onSaved = () => { void reload(true) }

  const onToggle = async (row: AlertWebhookRow) => {
    await updateAlertWebhook(row.id, { is_enabled: !row.is_enabled })
    await reload(true)
  }

  // 测试按钮在请求中禁用：5 秒超时 + 一次尝试，点两下就会往群里发两条一模一样的消息
  const onTest = async (row: AlertWebhookRow) => {
    setTestingId(row.id)
    try {
      const result = await testAlertWebhook(row.id)
      if (result.ok) toast.success(`测试消息已发送到「${row.name}」`)
      else toast.error(result.error || '测试消息发送失败')
      await reload(true)
    } catch (e) {
      toast.error(errorText(e, '测试发送失败'))
    } finally {
      setTestingId(null)
    }
  }

  const onDelete = async (row: AlertWebhookRow) => {
    const ok = await confirm({
      title: `删除「${row.name}」？`,
      content: '删除后新告警不再推送到这个群，历史发送记录一并消失；已发出的消息不受影响。',
      okText: '删除',
      danger: true,
    })
    if (!ok) return
    try {
      await deleteAlertWebhook(row.id)
      toast.success('已删除')
      await reload(true)
    } catch (e) {
      toast.error(errorText(e, '删除失败'))
    }
  }

  const columns: DataColumn<AlertWebhookRow>[] = [
    { key: 'name', header: '名称', primary: true, width: 160, cell: (r) => <span className="font-medium">{r.name}</span> },
    { key: 'kind', header: '类型', width: 110, cell: (r) => <Badge tone="info">{KIND_LABEL[r.kind]}</Badge> },
    {
      key: 'url', header: '地址', hideOnMobile: true,
      cell: (r) => (
        <span
          className="block truncate"
          title="只显示主机与末 4 位；完整地址含凭据，服务端不会回传"
          style={{ color: 'var(--fg-muted)', fontFamily: '"SF Mono",Consolas,monospace', fontSize: 11.5 }}
        >
          {r.url_masked}
        </span>
      ),
    },
    { key: 'min_severity', header: '最低级别', width: 90, cell: (r) => <StatusTag domain="alertSeverity" value={r.min_severity} /> },
    {
      key: 'is_enabled', header: '启用', width: 70,
      cell: (r) => <EnableSwitch checked={r.is_enabled} onToggle={() => onToggle(r)} />,
    },
    {
      key: 'last', header: '最近一次发送', width: 220,
      cell: (r) => {
        if (!r.last_status) return <span style={{ color: 'var(--fg-subtle)' }}>还没有发送过</span>
        const meta = STATUS_META[r.last_status]
        return (
          <span className="flex flex-col gap-0.5">
            <span className="flex items-center gap-1.5">
              <TimeCell value={r.last_sent_at} />
              <Badge tone={meta.tone}>{meta.label}</Badge>
            </span>
            {r.last_error && (
              <span className="block truncate text-[11.5px]" style={{ color: 'var(--fg-muted)' }} title={r.last_error}>
                {r.last_error}
              </span>
            )}
          </span>
        )
      },
    },
    {
      key: 'actions', header: '操作', width: 150, pinRight: true,
      cell: (r) => (
        <RowActions
          actions={[{ key: 'test', label: testingId === r.id ? '发送中…' : '发送测试', icon: <Send />, disabled: testingId === r.id, onSelect: () => onTest(r) }]}
          more={[
            { key: 'edit', label: '编辑', icon: <Pencil />, onSelect: () => openEdit(r) },
            { key: 'delete', label: '删除', icon: <Trash2 />, danger: true, onSelect: () => onDelete(r) },
          ]}
        />
      ),
    },
  ]

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3">
      <div className="flex shrink-0 flex-wrap items-center justify-between gap-2">
        <p className="m-0 text-[13px]" style={{ color: 'var(--fg-muted)' }}>
          已配置 {rows.length} / {MAX_WEBHOOKS} 个群机器人。新告警（新告警或超过静默期重新打开）会推送一次，
          静默期内的重复只累加次数。
        </p>
        <Button
          variant="primary" size="md" icon={<Plus />}
          disabled={atLimit}
          title={atLimit ? `最多 ${MAX_WEBHOOKS} 个，请先删除不用的` : undefined}
          onClick={openCreate}
        >
          新建群机器人
        </Button>
      </div>
      <DataTable
        columns={columns}
        rows={rows}
        rowKey={(r) => r.id}
        loading={loading}
        error={error}
        onRetry={() => reload()}
        empty={
          <EmptyState
            description="还没有配置群机器人。配置后，新告警会同时推送到群里，值班的人不必盯着本页也能第一时间知道。"
            action={{ label: '新建群机器人', onClick: openCreate }}
          />
        }
      />
      <AlertWebhookForm open={formOpen} editing={editing} onClose={() => setFormOpen(false)} onSaved={onSaved} />
    </div>
  )
}
