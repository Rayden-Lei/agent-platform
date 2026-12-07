import client from './client'
import { batchAction, del, downloadFile, get, post, put, type Page, type PageQuery } from './core'

// ===== 知识库（docs/04 4.8，含文档上传、检索、切片查看）=====
export interface KnowledgeBaseRow {
  id: number
  name: string
  description: string | null
  // 绑定的向量模型（2026-11-08 起是外键，建库时定、之后不可改）；模型被删时快照为 null
  embedding_model_id: number
  embedding_model: { id: number; name: string; model_name: string; dim: number } | null
  chunk_size: number
  chunk_overlap: number
  is_public: boolean
  visible_roles: string[]
  policy_version: number
  document_count: number
  ready_count: number
  failed_count: number
  processing_count: number
  chunk_count: number
  token_count: number
  created_by: number | null
  created_by_username: string | null
  created_at: string | null
  updated_at: string | null
}
// 编辑只改这四项（多带字段服务端 422）；权限走 updateKBAccess，向量模型建库后不可改（docs/15 KB-01）
export interface KnowledgeBaseUpdateInput {
  name: string
  description?: string
  chunk_size?: number
  chunk_overlap?: number
}
export interface KbAccessInput { is_public: boolean; visible_roles: string[] }
// 新建：另带绑定的向量模型与初始访问权限。
// embedding_model_id 必填：入库与检索都按这个模型走，不存在/已停用服务端会拒（404 / 400）
export interface KnowledgeBaseInput extends KnowledgeBaseUpdateInput, Partial<KbAccessInput> { embedding_model_id: number }
// 绑定本库的智能体：草稿绑定（in_draft）或在线智能体的线上版本绑定（in_live）
export interface KbBoundAgent { id: number; name: string; status: string; in_draft: boolean; in_live: boolean }
// 各身份能否检索本库：服务端用检索闸门同一函数算出，前端不另写规则；anonymous 是分享链接的匿名访客
export interface KbAccess { admin: boolean; developer: boolean; caller: boolean; anonymous: boolean }
export interface KnowledgeBaseDetail extends KnowledgeBaseRow { agents: KbBoundAgent[]; access: KbAccess }
// 访问权限的变更记录：create 是建库时的初始权限（before 为空），update_access 是之后的每次修改
export interface KbAccessChange { id: number; action: 'create' | 'update_access'; username: string | null; created_at: string | null; before: KbAccessInput | null; after: KbAccessInput }
export type DocumentStatus = 'uploading' | 'parsing' | 'chunking' | 'ready' | 'failed'
export interface DocumentRow {
  id: number
  kb_id: number
  name: string
  file_type: string
  status: DocumentStatus | string
  chunk_count: number // 已入库切片数，处理中逐批递增
  chunk_total: number | null // 分片后确定的计划切片总数；解析阶段为空
  // 文档启停（docs/15 KB-04）：停用后整篇切片不参与检索，切片与处理进度保留
  is_enabled: boolean
  // 人工新增的切片数：chunk_count 只算解析产物（处理进度按它算），人工的单独给
  manual_chunk_count: number
  error: string | null
  created_at: string | null
  processing_started_at: string | null // 开始向量化入库的时间
  finished_at: string | null // ready / failed 的时间
  heartbeat_at: string | null // 每批提交刷新；长时间不动即中断
  resume_offset: number // 本次处理从第几片接着做（续处理时非 0）
  processing_node: string | null // 负责处理的后端节点（主机名）
}
// 切片来源：parsed 是解析产物（重新解析 / 续处理会重建），manual 是人工新增（重建时保留，D-29）
export type ChunkSource = 'parsed' | 'manual'
export interface ChunkRow {
  id: number
  content: string
  // meta 里除解析定位（index / page / sheet / row / heading / table）外还有入库时的向量后端快照
  meta: Record<string, unknown>
  token_count: number
  is_enabled: boolean
  source: ChunkSource | string
  created_at: string | null
  updated_at: string | null
  updated_by: number | null
  updated_by_username: string | null
}
// 切片列表：在分页结构上额外带文档维度信息，方便页面直接展示所属文档
export interface ChunkPage extends Page<ChunkRow> { doc_id: number; doc_name: string }
export interface ChunkInput { content: string }
export interface ChunkUpdateInput { content?: string; is_enabled?: boolean }
export type ChunkBatchAction = 'enable' | 'disable' | 'delete'
// 新增 / 编辑切片的响应：embedding_degraded 为真表示向量服务降级成了 hash 向量，语义检索效果会变差
export interface ChunkSaved extends ChunkRow { embedding_degraded?: boolean }
export interface SearchHit {
  content: string
  score: number
  chunk_id: number
  doc_id: number
  doc_name: string
  meta: Record<string, unknown>
  vector_score?: number
  keyword_score?: number
  matched_keywords?: string[]
  rerank_mode?: 'model' | 'lexical' | null // 本条经过的重排后端；未配置重排模型时为 lexical
  rerank_score?: number | null // 模型重排分（0～1），词法重排时为空
}
export interface SearchStats {
  query: string
  keywords: string[]
  candidate_count: number
  acl_rejected: number
  returned: number
  top_score: number
  mean_score: number
  lexical_hit_count: number
  rerank_mode?: 'model' | 'lexical' | null
  timings?: Record<string, number> // 各阶段耗时（毫秒）：embed_ms / vector_ms / keyword_ms / rerank_ms，另有 keyword_count
  kb_denied: boolean // 当前角色无权检索这个库（按知识库当前权限判定），此时不召回、各项统计为 0
  // 这个库当前检索不了：绑定的向量模型被删 / 停用 / 维度不受支持。此时该库不出结果（不退回全局配置，
  // 那会拿错向量空间去比，维度不同直接报错、维度相同则安静地返回垃圾结果），reason 是具体原因
  kb_unsearchable?: string | null
}

export const listKBs = (params?: PageQuery) => get<Page<KnowledgeBaseRow>>('/knowledge-bases', params)
export const getKB = (id: number) => get<KnowledgeBaseDetail>(`/knowledge-bases/${id}`)
export const createKB = (data: KnowledgeBaseInput) => post<KnowledgeBaseRow>('/knowledge-bases', data)
export const updateKB = (id: number, data: KnowledgeBaseUpdateInput) => put<KnowledgeBaseRow>(`/knowledge-bases/${id}`, data)
export const updateKBAccess = (id: number, data: KbAccessInput) => put<KnowledgeBaseDetail>(`/knowledge-bases/${id}/access`, data)
export const listKBAccessChanges = (id: number, params?: PageQuery) => get<Page<KbAccessChange>>(`/knowledge-bases/${id}/access-log`, params)
export const deleteKB = (id: number) => del(`/knowledge-bases/${id}`)
export const batchKBs = (ids: number[]) => batchAction('/knowledge-bases', ids, 'delete')
export const listDocs = (kbId: number, params?: PageQuery) => get<Page<DocumentRow>>(`/knowledge-bases/${kbId}/documents`, params)
// 上传策略：允许的扩展名与单个文件大小上限（MB），服务端是权威（不合规 400 / 413），前端只做上传前预检
export interface UploadPolicy { extensions: string[]; max_mb: number }
export const getUploadPolicy = () => get<UploadPolicy>('/knowledge-bases/upload-policy')
// 文档上传走 FormData，axios 会自动带 multipart/form-data 请求头；不设超时（默认 30 秒），几十 MB 的表格传到对象存储要一两分钟
export const uploadDoc = (kbId: number, file: File, onProgress?: (percent: number) => void) => {
  const fd = new FormData()
  fd.append('file', file)
  return client.post(`/knowledge-bases/${kbId}/documents`, fd, {
    timeout: 0,
    onUploadProgress: (e) => { if (onProgress && e.total) onProgress(Math.round((e.loaded / e.total) * 100)) },
  }) as unknown as Promise<{ id: number; kb_id: number; name: string; file_type: string; status: string }>
}
export const deleteDoc = (kbId: number, docId: number) => del(`/knowledge-bases/${kbId}/documents/${docId}`)
// 重新解析：失败的文档重试，或切片参数改了之后重建；处理中的文档 400
// 中断后继续：失败或已无心跳的处理中文档，从已入库的切片接着做；正常处理中 400
export const resumeDoc = (kbId: number, docId: number) => post<{ id: number; status: string; chunk_count: number; chunk_total: number | null }>(`/knowledge-bases/${kbId}/documents/${docId}/resume`)
export const reprocessDoc = (kbId: number, docId: number) => post<{ id: number; status: string }>(`/knowledge-bases/${kbId}/documents/${docId}/reprocess`)
export const batchDocs = (kbId: number, ids: number[], action: 'delete' | 'reprocess') => batchAction(`/knowledge-bases/${kbId}/documents`, ids, action)
// 单篇文档详情：与列表项同形（含 is_enabled、manual_chunk_count），给文档二级页用
export const getDoc = (kbId: number, docId: number) => get<DocumentRow>(`/knowledge-bases/${kbId}/documents/${docId}`)
// 文档启停：停用后整篇不参与检索，切片与处理进度保留
export const updateDocEnabled = (kbId: number, docId: number, isEnabled: boolean) =>
  put<DocumentRow>(`/knowledge-bases/${kbId}/documents/${docId}`, { is_enabled: isEnabled })
// 下载原文件：文件名由服务端 Content-Disposition 给出，本地兜底名用文档名
export const downloadDoc = (kbId: number, docId: number, filename: string) =>
  downloadFile(`/knowledge-bases/${kbId}/documents/${docId}/download`, filename)
// 需要重建的切片（docs/04 知识库一节）：degraded 入库时降级成 hash 向量；other_dim 不在本库当前维度的列里（检索被排除）；
// other_model 入库时的模型名与当前绑定的不同。文档列表带 needs_rebuild=true 列出涉及的文档，重建 = 批量重新解析
export interface KbRebuildStatus {
  kb_id: number
  stale_documents: number
  stale_chunks: number
  by_reason: { degraded: number; other_dim: number; other_model: number }
}
export const getKbRebuildStatus = (kbId: number) => get<KbRebuildStatus>(`/knowledge-bases/${kbId}/rebuild-status`)
export const searchKB = (kbId: number, data: { query: string; top_k?: number; debug?: boolean }) => post<{ items: SearchHit[]; stats?: SearchStats }>(`/knowledge-bases/${kbId}/search`, data)
// 切片列表：服务端分页，可按正文、启停、来源筛选（q 按字面量匹配，最长 200）
export const listDocChunks = (kbId: number, docId: number, params?: PageQuery) =>
  get<ChunkPage>(`/knowledge-bases/${kbId}/documents/${docId}/chunks`, params)
// 人工新增切片：去空白后 1～8000 字；文档处理中 400
export const createChunk = (kbId: number, docId: number, data: ChunkInput) =>
  post<ChunkSaved>(`/knowledge-bases/${kbId}/documents/${docId}/chunks`, data)
// 编辑切片：content 变化才重算向量，is_enabled 只改启停（至少给一个）
export const updateChunk = (kbId: number, docId: number, chunkId: number, data: ChunkUpdateInput) =>
  put<ChunkSaved>(`/knowledge-bases/${kbId}/documents/${docId}/chunks/${chunkId}`, data)
export const deleteChunk = (kbId: number, docId: number, chunkId: number) =>
  del(`/knowledge-bases/${kbId}/documents/${docId}/chunks/${chunkId}`)
// 批量启用 / 停用 / 删除：逐条独立执行，返回成功与失败清单
export const batchChunks = (kbId: number, docId: number, ids: number[], action: ChunkBatchAction) =>
  batchAction(`/knowledge-bases/${kbId}/documents/${docId}/chunks`, ids, action)

// 知识库导出（docs/15 KB-16）：把一个库的全部切片导出成 CSV / JSONL（服务端按整个库生成，不是当前页）。
// 文件名与后端 Content-Disposition 同格式：kb-<id>-YYYYMMDD.csv / .jsonl（后端按 UTC 日期取，这里也用 UTC，
// 否则东八区早上导出时两边算出的日期会差一天，用户拿到的是两个名字）。
export type KbExportFormat = 'csv' | 'jsonl'
export const exportKB = (kbId: number, format: KbExportFormat = 'csv') => {
  const d = new Date()
  const pad = (n: number) => String(n).padStart(2, '0')
  const stamp = `${d.getUTCFullYear()}${pad(d.getUTCMonth() + 1)}${pad(d.getUTCDate())}`
  return downloadFile(`/knowledge-bases/${kbId}/export`, `kb-${kbId}-${stamp}.${format}`, { format })
}
