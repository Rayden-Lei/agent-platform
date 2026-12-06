import { useState } from 'react'
import { toast } from 'sonner'
import { ChevronDown, Loader2, Pencil, Trash2 } from 'lucide-react'
import { useNavigate, useParams } from 'react-router-dom'
import { deleteKB, exportKB, getKB, getUploadPolicy, listKBAccessChanges, updateKBAccess, type KbAccessInput, type KbExportFormat } from '../api'
import { useAsyncData } from '../hooks/useAsyncData'
import { useAuth } from '../store/auth'
import DetailPage from '../components/layout/DetailPage'
import StatusTag from '../components/common/StatusTag'
import ResourceLink from '../components/common/ResourceLink'
import EmptyState from '../components/common/EmptyState'
import EmbeddingAlert from '../components/kb/EmbeddingAlert'
import KbForm from '../components/kb/KbForm'
import DocTable from '../components/kb/DocTable'
import SearchEval from '../components/kb/SearchEval'
import KbStats from '../components/kb/KbStats'
import KbAccessTab from '../components/kb/KbAccessTab'
import Badge from '../components/ui/Badge'
import Button from '../components/ui/Button'
import InlineConfirm from '../components/ui/InlineConfirm'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/shadcn/dropdown-menu'
import { statusLabel } from '../constants/status'
import { errorText } from '../utils/errors'
import { formatNumber } from '../utils/format'

// 知识库详情页：文档（上传 / 筛选 / 重新解析 / 切片）/ 检索评测 / 统计 / 访问权限 / 引用它的智能体；头部编辑与删除。
export default function KbDetail() {
  const { id } = useParams()
  const navigate = useNavigate()
  const kbId = Number(id)
  const myRole = useAuth((s) => s.user?.role)
  const { data: kb, loading, error, reload } = useAsyncData(() => getKB(kbId), [kbId], { errorText: '加载知识库失败' })
  // 上传策略（扩展名白名单与大小上限）由服务端下发，文档页签据此设 accept 与上传前预检
  const { data: uploadPolicy } = useAsyncData(getUploadPolicy, [], { errorText: '加载上传策略失败' })
  // 访问权限的变更记录只取最近 20 条（页签里注明总数）
  const changes = useAsyncData(() => listKBAccessChanges(kbId, { page: 1, page_size: 20 }), [kbId], { errorText: '加载变更记录失败' })
  const [editing, setEditing] = useState(false)
  const [savingAccess, setSavingAccess] = useState(false)
  const [exporting, setExporting] = useState(false)
  const remove = async () => { try { await deleteKB(kbId); toast.success('已删除'); navigate('/knowledge-bases') } catch (e) { toast.error(errorText(e, '删除失败')) } }
  // 服务端导出：把整个库的切片导出成 CSV / JSONL（不是当前页）。失败时后端返回 {detail}，用页面的 toast 口径显示。
  const doExport = async (format: KbExportFormat) => {
    if (exporting) return
    setExporting(true)
    try {
      await exportKB(kbId, format)
    } catch (e) {
      toast.error(errorText(e, '导出失败'))
    } finally {
      setExporting(false)
    }
  }
  const saveAccess = async (policy: KbAccessInput) => {
    setSavingAccess(true)
    try {
      await updateKBAccess(kbId, policy)
      toast.success('访问权限已保存，立即生效')
      reload(true)
      changes.reload(true)
    } catch (e) { toast.error(errorText(e, '保存失败')) } finally { setSavingAccess(false) }
  }

  return (
    <>
      <DetailPage
        crumbs={[{ label: '知识库', to: '/knowledge-bases' }, { label: kb?.name ?? `#${kbId}` }]}
        title={kb?.name ?? ''}
        tags={kb && (
          <span className="inline-flex flex-wrap items-center gap-1.5">
            <StatusTag domain="visibility" value={kb.is_public} />
            {!kb.is_public && (kb.visible_roles || []).map((r) => <Badge key={r} tone="neutral">{statusLabel('role', r)}</Badge>)}
            {/* 绑定的向量模型：2026-11-08 起是外键，展示名称与维度；被删时明确提示（否则会以为检索正常） */}
            <Badge tone={kb.embedding_model ? 'accent' : 'danger'}>
              {kb.embedding_model ? `${kb.embedding_model.name} · ${kb.embedding_model.dim} 维` : '向量模型已删除'}
            </Badge>
          </span>
        )}
        meta={kb ? [
          {
            label: '文档',
            value: (
              <span className="inline-flex flex-wrap items-center gap-1.5">
                {kb.document_count}
                {kb.failed_count > 0 && <Badge tone="danger">失败 {kb.failed_count}</Badge>}
                {kb.processing_count > 0 && <Badge tone="info">处理中 {kb.processing_count}</Badge>}
              </span>
            ),
          },
          { label: '切片 / Token', value: `${formatNumber(kb.chunk_count)} / ${formatNumber(kb.token_count)}` },
          { label: '切片参数', value: `${kb.chunk_size} / 重叠 ${kb.chunk_overlap}` },
          { label: '创建人', value: kb.created_by_username || '-' },
        ] : []}
        loading={loading && !kb}
        error={error}
        onRetry={() => reload()}
        backTo="/knowledge-bases"
        extra={kb && (
          <>
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button variant="secondary" size="md" disabled={exporting}>
                  {exporting ? <Loader2 className="size-3.5 animate-spin" /> : <ChevronDown className="size-3.5" />}
                  导出
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                <DropdownMenuItem onSelect={() => doExport('csv')}>导出为 CSV</DropdownMenuItem>
                <DropdownMenuItem onSelect={() => doExport('jsonl')}>导出为 JSONL</DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
            <Button variant="secondary" size="md" onClick={() => setEditing(true)}>
              <Pencil className="size-3.5" />编辑
            </Button>
            <InlineConfirm message="确定删除？文档与切片会一并删除" danger onConfirm={remove}>
              <Button variant="danger" size="md"><Trash2 className="size-3.5" />删除</Button>
            </InlineConfirm>
          </>
        )}
        tabs={kb ? [
          {
            key: 'documents', label: `文档（${kb.document_count}）`,
            children: (
              <div className="flex flex-col gap-3">
                <EmbeddingAlert />
                <DocTable kbId={kb.id} uploadPolicy={uploadPolicy} onChanged={() => reload(true)} />
              </div>
            ),
          },
          { key: 'search', label: '检索评测', children: <SearchEval kbId={kb.id} /> },
          { key: 'stats', label: '统计', children: <KbStats kb={kb} /> },
          {
            key: 'access', label: '访问权限', children: (
              <KbAccessTab kb={kb} myRole={myRole} saving={savingAccess} onSave={saveAccess} changes={changes.data?.items ?? null}
                changesTotal={changes.data?.total} changesError={changes.error} onRetryChanges={() => changes.reload()} />
            ),
          },
          {
            key: 'agents', label: `引用（${kb.agents.length}）`, children: kb.agents.length ? (
              <div className="flex flex-col gap-2">
                <p className="m-0 text-[12.5px] text-muted-foreground">草稿或线上版本绑定了该知识库的智能体；改权限或重新解析会影响它们的检索结果。</p>
                {kb.agents.map((a) => (
                  <span key={a.id} className="inline-flex flex-wrap items-center gap-1.5">
                    <ResourceLink type="agent" id={a.id} name={a.name} showIcon />
                    <StatusTag domain="agent" value={a.status} />
                    {a.in_live && <Badge tone="neutral">线上版本</Badge>}
                    {a.in_draft && <Badge tone="neutral">草稿</Badge>}
                  </span>
                ))}
              </div>
            ) : <EmptyState description="还没有智能体绑定该知识库；在智能体表单里选择即可" />,
          },
        ] : []}
      />
      <KbForm open={editing} editing={kb} onClose={() => setEditing(false)} onSaved={() => reload(true)} />
    </>
  )
}
