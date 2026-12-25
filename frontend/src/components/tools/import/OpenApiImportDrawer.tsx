import { useRef } from 'react'
import { toast } from 'sonner'
import { Upload } from 'lucide-react'
import { Textarea } from '@/components/shadcn/textarea'
import Notice from '../../common/Notice'
import Button from '../../ui/Button'
import Drawer from '../../ui/Drawer'
import ImportSettingsForm from './ImportSettingsForm'
import OperationList from './OperationList'
import { useOpenApiImport } from './useOpenApiImport'

// 导入接口文档（docs/15 RS-07）：先读入文档，再勾选要哪些接口、填一次服务地址与鉴权，一次建好一批 HTTP 工具。
interface Props {
  open: boolean
  groups: string[]
  onClose: () => void
  /** 建出了工具就调：列表与分组要刷新 */
  onImported: () => void
}

export default function OpenApiImportDrawer({ open, groups, onClose, onImported }: Props) {
  const s = useOpenApiImport(onImported)
  const close = () => { s.reset(); onClose() }
  const count = s.selected.size

  const onSubmit = async () => {
    const result = await s.submit()
    if (!result) return
    const { created, failed } = result
    if (!failed.length) { toast.success(`已导入 ${created.length} 个工具`); close(); return }
    toast.warning(`导入了 ${created.length} 个，${failed.length} 个没成功，原因写在对应的接口下面`)
  }

  return (
    <Drawer
      open={open}
      onClose={close}
      width={880}
      title="导入接口文档"
      description="支持 OpenAPI 3.x 与 Swagger 2.0，JSON 或 YAML，最大 1 MB"
      error={s.error}
      footer={s.preview ? (
        <>
          <Button variant="ghost" size="md" disabled={s.busy} onClick={s.clearPreview}>换一份文档</Button>
          <Button variant="primary" size="md" disabled={s.busy || !count} onClick={onSubmit}>{s.busy ? '导入中…' : count ? `导入 ${count} 个` : '导入'}</Button>
        </>
      ) : (
        <>
          <Button variant="ghost" size="md" onClick={close}>取消</Button>
          <Button variant="primary" size="md" disabled={s.busy || !s.content.trim()} onClick={s.parse}>{s.busy ? '解析中…' : '下一步'}</Button>
        </>
      )}
    >
      {s.preview ? (
        <div className="flex flex-col gap-4">
          <div>
            <h3 className="m-0 text-[14px] font-semibold text-foreground">{s.preview.title || '未命名文档'} <span className="font-normal text-muted-foreground">{s.preview.version}</span></h3>
            {s.preview.notes.map((n) => <Notice key={n} className="mt-2" title={n} />)}
          </div>
          <ImportSettingsForm settings={s.settings} groups={groups} onChange={s.patchSettings} />
          <OperationList state={s} operations={s.preview.operations} />
        </div>
      ) : <SourceInput content={s.content} onChange={(v) => { s.setContent(v); s.setError(null) }} onFile={s.readFile} />}
    </Drawer>
  )
}

function SourceInput({ content, onChange, onFile }: { content: string; onChange: (v: string) => void; onFile: (file: File) => void }) {
  const fileRef = useRef<HTMLInputElement>(null)
  return (
    <div className="flex h-full flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <input ref={fileRef} type="file" accept=".json,.yaml,.yml,application/json" className="hidden" aria-label="接口文档文件"
          onChange={(e) => { const file = e.target.files?.[0]; e.target.value = ''; if (file) onFile(file) }} />
        <Button size="sm" variant="secondary" icon={<Upload />} onClick={() => fileRef.current?.click()}>选择文件</Button>
        <span className="text-[12.5px] text-muted-foreground">或把文档全文粘贴到下面</span>
      </div>
      <Textarea
        value={content} onChange={(e) => onChange(e.target.value)} spellCheck={false} aria-label="接口文档内容"
        placeholder={'openapi: 3.0.0\ninfo:\n  title: 订单系统\nservers:\n  - url: https://api.example.com/v1\npaths:\n  /orders/{id}:\n    get:\n      operationId: get_order\n      summary: 查询订单'}
        // field-sizing 会让大文档把抽屉撑得很长，固定占满剩余高度、自己滚
        className="min-h-[260px] flex-1 resize-none [field-sizing:fixed] font-mono text-[12.5px] leading-relaxed"
      />
      <p className="m-0 text-[12px] leading-relaxed text-muted-foreground">
        大多数后端框架都能直接给出这份文档，例如 FastAPI 的 /openapi.json、SpringDoc 的 /v3/api-docs；Apifox、Postman 也能导出。
        不支持填网址：平台不会代你访问任意地址，请先下载再导入。
      </p>
    </div>
  )
}
