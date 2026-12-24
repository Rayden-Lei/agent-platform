import { Pencil, Trash2, Zap } from 'lucide-react'
import type { EmbeddingModelRow } from '../../api'
import type { DataColumn } from '../table/DataTable'
import RowActions from '../table/RowActions'
import { CodeCell, CountCell, NameCell, UpdatedCell } from '../table/cells'
import Badge from '../ui/Badge'
import EnableSwitch from '../common/EnableSwitch'

interface Options {
  onOpen: (model: EmbeddingModelRow) => void
  onToggle: (model: EmbeddingModelRow) => Promise<unknown>
  onTest: (model: EmbeddingModelRow) => void
  onEdit: (model: EmbeddingModelRow) => void
  onDelete: (model: EmbeddingModelRow) => void
  /** 正在测试的模型 id：连通测试要真的发一次请求，慢的时候按钮要能看出在跑 */
  testingId: number | null
  canManage: boolean
  /** 可建 ANN 索引的维度（来自 /embedding-models/dims）：不在里面的维度检索走顺序扫描，列表要能看出来 */
  indexedDims: number[]
}

// 向量模型列表列定义。
// 三件事必须在列表上看得见：维度是否可索引、被几个知识库绑着（绑着就不能删/停）、连通是否测过。
export function buildEmbeddingColumns({ onOpen, onToggle, onTest, onEdit, onDelete, testingId, canManage, indexedDims }: Options): DataColumn<EmbeddingModelRow>[] {
  return [
    { key: 'name', header: '名称', sortable: true, primary: true, minWidth: 220, cell: (r) => <NameCell name={r.name} onOpen={() => onOpen(r)} description={r.model_name} /> },
    {
      key: 'dim', header: '维度', width: 130, align: 'right',
      // 每种受支持维度都有自己的列（2026-11-15），所以不再有"维度不匹配"；
      // 但超过 pgvector 索引上限的维度（3072）检索是顺序扫描，必须在列表上标出来，
      // 否则"这个库检索怎么这么慢"要从代码翻到 pgvector 版本才能解释
      cell: (r) => (indexedDims.includes(r.dim)
        ? <span className="tabular-nums">{r.dim}</span>
        : <Badge tone="warning" title={`${r.dim} 维超过向量索引上限，该维度的检索走顺序扫描（功能正常，代价是慢）`}>{r.dim} 维 无索引</Badge>),
    },
    // 被绑定的模型不能停用/删除（会让那些库无法入库与检索）
    { key: 'kbs_count', header: '知识库', width: 80, align: 'right', cell: (r) => <CountCell count={r.kbs_count} title={r.kbs_count ? `${r.kbs_count} 个知识库绑定了它，因此不能停用或删除` : undefined} /> },
    { key: 'api_base', header: '地址', minWidth: 220, hideOnMobile: true, cell: (r) => <CodeCell value={r.api_base} /> },
    { key: 'request_size', header: '单请求条数', width: 98, align: 'right', hideOnMobile: true, cell: (r) => <span className="tabular-nums">{r.request_size}</span> },
    { key: 'updated_at', header: '更新', width: 112, sortable: true, hideOnMobile: true, cell: (r) => <UpdatedCell at={r.updated_at} by={r.created_by_username} /> },
    { key: 'is_enabled', header: '启用', width: 70, cell: (r) => <EnableSwitch checked={r.is_enabled} disabled={!canManage} onToggle={() => onToggle(r)} /> },
    {
      key: 'actions', header: '操作', width: 126, pinRight: true,
      cell: (r) => (
        <RowActions
          actions={[{ key: 'test', label: testingId === r.id ? '测试中…' : '测试', icon: <Zap />, disabled: testingId === r.id, onSelect: () => onTest(r) }]}
          more={[
            { key: 'edit', label: '编辑', icon: <Pencil />, disabled: !canManage, onSelect: () => onEdit(r) },
            { key: 'delete', label: '删除', icon: <Trash2 />, danger: true, disabled: !canManage, confirm: `删除向量模型「${r.name}」？绑定了它的知识库将无法入库与检索。`, onSelect: () => onDelete(r) },
          ]}
        />
      ),
    },
  ]
}
