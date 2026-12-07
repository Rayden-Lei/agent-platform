import { useEffect, useState } from 'react'
import { toast } from 'sonner'
import { useNavigate, useParams } from 'react-router-dom'
import {
  batchChunks, downloadDoc, getDoc, getKB, listDocChunks, updateDocEnabled,
  type ChunkBatchAction, type ChunkRow, type DocumentRow,
} from '../api'
import { useAsyncData } from '../hooks/useAsyncData'
import { useBatchAction } from '../hooks/useBatchAction'
import { usePagedList } from '../hooks/usePagedList'
import { useQueryState } from '../hooks/useQueryState'
import ListPage from '../components/layout/ListPage'
import FilterBar from '../components/layout/FilterBar'
import EmptyState from '../components/common/EmptyState'
import ErrorState from '../components/common/ErrorState'
import BatchActionBar from '../components/common/BatchActionBar'
import BatchResultModal from '../components/common/BatchResultModal'
import DocHeader from '../components/kb/DocHeader'
import ChunkFilters, { type ChunkFiltersValue } from '../components/kb/ChunkFilters'
import ChunkList from '../components/kb/ChunkList'
import ChunkEditModal from '../components/kb/ChunkEditModal'
import { useChunkActions } from '../components/kb/useChunkActions'
import { PROCESSING_STATUSES } from '../components/kb/docProgress'
import Button from '../components/ui/Button'
import { errorText } from '../utils/errors'

// 文档二级页（docs/15 KB-04，D-01）：文档状态 / 切片数 / 启停 / 下载原文件 + 切片的人工维护
// （搜索、按启停与来源筛选、新增、编辑重算向量、启停、删除与批量）。
// 骨架同列表页：页头、提示、筛选、批量条钉死，只有切片列表滚动。
const PAGE_SIZE = 20
const FILTER_DEFAULTS: ChunkFiltersValue = { q: undefined, is_enabled: undefined, source: undefined }

// 切片可写：文档处理中管道正在按批写入，人工改动会和续处理打架（后端 400，这里提前禁用）
const editable = (doc: DocumentRow | null) => !!doc && (doc.status === 'ready' || doc.status === 'failed')
const BATCH_TEXT: Record<ChunkBatchAction, string> = { enable: '已启用', disable: '已停用', delete: '已删除' }

export default function KbDocumentDetail() {
  const { id, docId } = useParams()
  // 换文档（改 URL、浏览器前进后退）时整页重挂：切片列表的取数函数走 ref、不会自己重拉，
  // 选中项与编辑弹窗也都属于上一篇文档，不能沿用
  return <DocumentDetail key={`${id}/${docId}`} kbId={Number(id)} documentId={Number(docId)} />
}

function DocumentDetail({ kbId, documentId }: { kbId: number; documentId: number }) {
  const navigate = useNavigate()
  const [filters, setFilters, resetFilters] = useQueryState(FILTER_DEFAULTS)
  const [editing, setEditing] = useState<{ chunk: ChunkRow | null } | null>(null)
  const [downloading, setDownloading] = useState(false)
  const kb = useAsyncData(() => getKB(kbId), [kbId], { errorText: '加载知识库失败' })
  const doc = useAsyncData(() => getDoc(kbId, documentId), [kbId, documentId], { errorText: '加载文档失败' })
  const list = usePagedList<ChunkRow>((params) => listDocChunks(kbId, documentId, params), {
    filters, pageSize: PAGE_SIZE, selectable: true, syncUrl: true, errorText: '加载切片失败',
  })
  const onChanged = () => { list.reload(); doc.reload(true) }
  const actions = useChunkActions({ kbId, docId: documentId, onChanged })
  // 批量：逐条独立执行，有失败时弹结果窗逐条列原因（与文档列表等批量操作同一套，docs/07 第 3 节）
  const batch = useBatchAction(onChanged)
  const d = doc.data
  const canWrite = editable(d)

  // 勾选只作用于当前页：翻页清空；批量提交前再按本页 id 过滤一遍（URL 直接改页码时也不会带上别的页）
  const pageKeys = list.items.map((c) => c.id)
  const selected = list.selectedKeys.filter((id) => pageKeys.includes(id))
  const gotoPage = (page: number, pageSize: number) => { list.clearSelection(); list.load(page, pageSize) }
  const runBatch = async (action: ChunkBatchAction) => {
    await batch.run(() => batchChunks(kbId, documentId, selected, action), BATCH_TEXT[action])
    list.clearSelection()
  }

  // 文档还在处理中：每 3 秒静默刷新文档与切片（切片在逐批入库，写操作此时禁用），页面不可见时暂停。
  // 静默：不闪加载态、失败不弹提示（接口持续失败时每 3 秒一条会刷屏），错误留在页面的错误占位里
  const processing = !!d && PROCESSING_STATUSES.has(d.status)
  const reloadDoc = doc.reload
  const reloadList = list.reloadSilently
  useEffect(() => {
    if (!processing) return
    const timer = setInterval(() => {
      if (document.visibilityState !== 'visible') return
      reloadDoc(true)
      reloadList()
    }, 3000)
    return () => clearInterval(timer)
  }, [processing, reloadDoc, reloadList])

  // 删掉当前页最后一条后总数归零：页码回到第 1 页（usePagedList 只在 total>0 时回退）
  useEffect(() => {
    if (!list.loading && list.total === 0 && list.page > 1) { list.clearSelection(); list.load(1, list.pageSize) }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [list.total, list.page, list.loading])

  const download = async () => {
    if (!d || downloading) return
    setDownloading(true)
    try { await downloadDoc(kbId, documentId, d.name) } catch (e) { toast.error(errorText(e, '下载失败')) } finally { setDownloading(false) }
  }

  const totalPages = Math.max(1, Math.ceil(list.total / list.pageSize))

  return (
    <>
      <ListPage
        header={
          <DocHeader
            kbId={kbId} kbName={kb.data?.name} doc={d} documentId={documentId}
            downloading={downloading} readOnly={!canWrite} onDownload={download}
            onToggleEnabled={async () => { if (d) { await updateDocEnabled(kbId, documentId, !d.is_enabled); doc.reload(true) } }}
            onBack={() => navigate(`/knowledge-bases/${kbId}`)}
          />
        }
        alert={d && !canWrite ? (
          <p
            className="m-0 rounded-lg px-3 py-2 text-[12.5px] text-foreground"
            style={{ background: 'var(--warning-soft)', border: '1px solid color-mix(in srgb, var(--warning) 32%, transparent)' }}
          >
            文档正在处理中，暂不能新增、编辑、删除或启停切片，请稍后再试。
          </p>
        ) : null}
        filters={
          <FilterBar
            onReset={resetFilters}
            onRefresh={list.reload}
            loading={list.loading}
            activeCount={Object.values(filters).filter(Boolean).length}
            extra={<Button variant="primary" size="sm" disabled={!canWrite} onClick={() => setEditing({ chunk: null })}>新增切片</Button>}
          >
            <ChunkFilters filters={filters} onChange={setFilters} />
          </FilterBar>
        }
        batch={
          // 文档处理中不能写：批量条整条不出现（后端会对每条 400）
          canWrite ? (
            <BatchActionBar count={selected.length} onClear={list.clearSelection} running={batch.running} actions={[
              { key: 'enable', label: '批量启用', run: () => runBatch('enable') },
              { key: 'disable', label: '批量停用', run: () => runBatch('disable') },
              { key: 'delete', label: '批量删除', danger: true, confirm: `删除选中的 ${selected.length} 条切片？删除后无法恢复`, run: () => runBatch('delete') },
            ]} />
          ) : undefined
        }
      >
        {/* 只有一次都没取到文档时才整块报错；已有数据时轮询偶发失败不能把列表整块换掉 */}
        {doc.error && !d ? (
          <ErrorState message={doc.error} onRetry={() => doc.reload()} />
        ) : (
          <div className="flex min-h-0 flex-1 flex-col gap-2">
            <div className="min-h-0 flex-1 overflow-auto">
              {list.loading && list.items.length === 0 ? (
                <p className="m-0 py-10 text-center text-[13px] text-muted-foreground">加载中…</p>
              ) : list.error && list.items.length === 0 ? (
                <ErrorState message={list.error} onRetry={list.reload} />
              ) : list.items.length === 0 ? (
                <EmptyState description={Object.values(filters).some(Boolean)
                  ? '没有匹配的切片，换个关键词或清掉筛选'
                  : canWrite ? '该文档还没有切片，可以点"新增切片"人工补充' : '该文档还没有切片，处理完成后会自动生成'} />
              ) : (
                <ChunkList
                  items={list.items}
                  offset={(list.page - 1) * list.pageSize}
                  selectedKeys={list.selectedKeys}
                  onSelectionChange={list.setSelectedKeys}
                  readOnly={!canWrite}
                  onToggleEnabled={actions.toggle}
                  onEdit={(chunk) => setEditing({ chunk })}
                  onDelete={actions.remove}
                />
              )}
            </div>
            {list.error && list.items.length > 0 && <ErrorState compact message={list.error} onRetry={list.reload} />}
            {list.total > 0 && (
              <div className="flex shrink-0 flex-wrap items-center justify-between gap-2">
                <span className="text-[12px] text-muted-foreground">共 {list.total.toLocaleString()} 条切片</span>
                <div className="flex items-center gap-1">
                  <Button size="sm" variant="secondary" disabled={list.page <= 1} onClick={() => gotoPage(list.page - 1, list.pageSize)}>上一页</Button>
                  <span className="px-1 text-[12px] text-muted-foreground">{list.page} / {totalPages}</span>
                  <Button size="sm" variant="secondary" disabled={list.page >= totalPages} onClick={() => gotoPage(list.page + 1, list.pageSize)}>下一页</Button>
                </div>
              </div>
            )}
          </div>
        )}
      </ListPage>
      <ChunkEditModal
        open={!!editing}
        chunk={editing?.chunk ?? null}
        saving={actions.saving}
        onClose={() => setEditing(null)}
        onSubmit={(content) => actions.save(content, editing?.chunk ?? null)}
      />
      <BatchResultModal result={batch.result} onClose={batch.closeResult} nameOf={(id) => `切片 #${id}`} />
    </>
  )
}
