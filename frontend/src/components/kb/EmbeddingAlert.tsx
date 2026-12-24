import { Link } from 'react-router-dom'
import Notice from '../common/Notice'
import { useSystemStatus } from '../../hooks/useSystemStatus'

// 向量后端降级提示：检索质量会明显下降，必须在建库 / 上传 / 评测的页面直接告诉使用者（docs/07 第 3 节）。
export default function EmbeddingAlert() {
  const { status, error } = useSystemStatus()
  if (error && !status) return <Notice tone="error" title="系统状态获取失败">{error}</Notice>
  const embedding = status?.embedding
  if (!embedding || embedding.mode !== 'hash') return null
  return (
    <Notice
      title="检索正在使用本地兜底向量，按意思找内容的能力有限"
      action={<Link to="/embedding-models" className="text-[12.5px] leading-[22px] text-primary hover:underline">检查向量模型</Link>}
    >
      {embedding.reason}{embedding.last_error && <>（{embedding.last_error.error}）</>}。向量模型恢复后，对这段时间上传的文档执行“重新解析”。
    </Notice>
  )
}
