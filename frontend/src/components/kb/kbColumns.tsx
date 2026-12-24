import { FolderOpen, Pencil, Trash2 } from 'lucide-react'
import type { KnowledgeBaseRow } from '../../api'
import type { DataColumn } from '../table/DataTable'
import RowActions from '../table/RowActions'
import { NameCell, StackCell, UpdatedCell } from '../table/cells'
import Badge from '../ui/Badge'
import StatusTag from '../common/StatusTag'
import { statusLabel } from '../../constants/status'
import { formatNumber } from '../../utils/format'

interface Options {
  onEdit: (kb: KnowledgeBaseRow) => void
  onDelete: (kb: KnowledgeBaseRow) => void
}

// 知识库列表列定义：名称进详情页，描述在名称下面；文档列显示失败 / 处理中的数量；切片与 token 总量来自列表接口。
export function buildKbColumns({ onEdit, onDelete }: Options): DataColumn<KnowledgeBaseRow>[] {
  return [
    { key: 'name', header: '名称', primary: true, sortable: true, minWidth: 220, cell: (r) => <NameCell name={r.name} to={`/knowledge-bases/${r.id}`} description={r.description} /> },
    {
      key: 'is_public', header: '权限', width: 140, hideOnMobile: true,
      cell: (r) => (
        <span className="inline-flex flex-wrap items-center gap-1">
          <StatusTag domain="visibility" value={r.is_public} />
          {!r.is_public && (r.visible_roles || []).map((role) => <Badge key={role} tone="neutral">{statusLabel('role', role)}</Badge>)}
        </span>
      ),
    },
    {
      key: 'documents', header: '文档', width: 150,
      cell: (r) => (
        <span className="inline-flex items-center gap-1.5">
          <span className="tabular-nums">{r.document_count}</span>
          {r.failed_count > 0 && <Badge tone="danger" title="解析失败的文档，进详情页看原因并重新解析">失败 {r.failed_count}</Badge>}
          {r.processing_count > 0 && <Badge tone="info">处理中 {r.processing_count}</Badge>}
        </span>
      ),
    },
    {
      key: 'chunks', header: '切片', width: 130, align: 'right', hideOnMobile: true,
      cell: (r) => <StackCell sub={`${formatNumber(r.token_count)} token`}><span className="tabular-nums">{formatNumber(r.chunk_count)}</span></StackCell>,
    },
    {
      key: 'embedding_model', header: '向量模型', width: 180, hideOnMobile: true,
      // 不同知识库可以绑定不同维度的模型（2026-11-15 切片向量按维度分列），
      // 维度要直接显示出来：它决定检索走哪一列、以及是否走索引
      cell: (r) => (r.embedding_model
        ? <StackCell sub={`${r.embedding_model.dim} 维 · 切片 ${r.chunk_size} / 重叠 ${r.chunk_overlap}`}><span title={r.embedding_model.model_name}>{r.embedding_model.name}</span></StackCell>
        : <Badge tone="danger" title="绑定的向量模型已被删除，这个库无法入库与检索">模型已删除</Badge>),
    },
    { key: 'updated_at', header: '更新', width: 112, sortable: true, hideOnMobile: true, cell: (r) => <UpdatedCell at={r.updated_at} by={r.created_by_username} /> },
    {
      key: 'actions', header: '操作', width: 126, pinRight: true,
      cell: (r) => (
        <RowActions
          actions={[{ key: 'docs', label: '文档', icon: <FolderOpen />, to: `/knowledge-bases/${r.id}` }]}
          more={[
            { key: 'edit', label: '编辑', icon: <Pencil />, onSelect: () => onEdit(r) },
            { key: 'delete', label: '删除', icon: <Trash2 />, danger: true, confirm: `删除知识库「${r.name}」？文档与切片会一并删除，无法恢复。`, onSelect: () => onDelete(r) },
          ]}
        />
      ),
    },
  ]
}
