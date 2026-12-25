import { useCallback, useMemo, useRef, useState } from 'react'
import { importOpenApi, OPENAPI_MAX_BYTES, OPENAPI_MAX_ITEMS, previewOpenApi, type OpenApiImportResult, type OpenApiOperation, type OpenApiPreview } from '../../../api'
import { errorText } from '../../../utils/errors'
import { authError, authFrom, authPayload, EMPTY_AUTH, type AuthValues } from '../ToolAuthFields'

// 导入接口文档的全部状态（docs/15 RS-07）：读入 → 预览 → 勾选改名 → 导入。
// 导入后不关：成功的标"已导入"，失败的把原因写在那一行，改个名字接着导。

export interface ImportSettings extends AuthValues { baseUrl: string; groupName: string; prefix: string; timeout: number }
const EMPTY: ImportSettings = { ...EMPTY_AUTH, baseUrl: '', groupName: '', prefix: '', timeout: 30 }
const NAME_MAX = 64

export function useOpenApiImport(onImported: () => void) {
  const [content, setContent] = useState('')
  const [preview, setPreview] = useState<OpenApiPreview | null>(null)
  const [settings, setSettings] = useState<ImportSettings>(EMPTY)
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set())
  const [renamed, setRenamed] = useState<Readonly<Record<string, string>>>({})
  const [done, setDone] = useState<ReadonlySet<string>>(new Set())
  const [failures, setFailures] = useState<Readonly<Record<string, string>>>({})
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // 解析途中关掉抽屉或换了文档，迟到的结果要作废，否则下次打开会看到上一份
  const seq = useRef(0)
  const clearPreview = useCallback(() => {
    seq.current += 1
    setBusy(false); setPreview(null); setSettings(EMPTY); setSelected(new Set()); setRenamed({}); setDone(new Set()); setFailures({}); setError(null)
  }, [])
  const reset = useCallback(() => { clearPreview(); setContent('') }, [clearPreview])

  const readFile = async (file: File) => {
    if (file.size > OPENAPI_MAX_BYTES) { setError(`文件 ${(file.size / 1024 / 1024).toFixed(1)} MB，超过 1 MB 上限，请只保留要用的接口`); return }
    try { setContent(await file.text()); setError(null) } catch (e) { setError(errorText(e, '读取文件失败')) }
  }

  const parse = async () => {
    if (!content.trim()) { setError('请先选择文件或粘贴接口文档'); return }
    const mine = ++seq.current
    setBusy(true); setError(null)
    try {
      const doc = await previewOpenApi(content)
      if (mine !== seq.current) return
      setPreview(doc)
      setSettings({ ...EMPTY, ...authFrom(doc.auth), baseUrl: doc.base_url, groupName: doc.title.slice(0, NAME_MAX) })
    } catch (e) { if (mine === seq.current) setError(errorText(e, '解析失败')) } finally { if (mine === seq.current) setBusy(false) }
  }

  const { prefix } = settings
  const nameOf = useCallback((op: OpenApiOperation) => renamed[op.key] ?? (prefix.trim() + op.name).slice(0, NAME_MAX), [renamed, prefix])
  const available = useMemo(() => (preview?.operations ?? []).filter((op) => !op.error && !done.has(op.key)), [preview, done])
  const rename = useCallback((key: string, name: string) => setRenamed((s) => ({ ...s, [key]: name })), [])
  const toggle = useCallback((keys: string[], on: boolean) => setSelected((s) => {
    const next = new Set(s)
    keys.forEach((k) => (on ? next.add(k) : next.delete(k)))
    return next
  }), [])

  const validate = (): string | null => {
    if (!/^https?:\/\/[^\s/]+/i.test(settings.baseUrl.trim())) return '请填写完整的服务地址，以 http:// 或 https:// 开头'
    if (!(settings.timeout >= 1 && settings.timeout <= 300)) return '超时请填 1～300 秒'
    if (selected.size > OPENAPI_MAX_ITEMS) return `一次最多导入 ${OPENAPI_MAX_ITEMS} 个，已选 ${selected.size} 个，请分几次导入`
    return authError(settings, false)
  }

  const submit = async (): Promise<OpenApiImportResult | null> => {
    const invalid = validate()
    if (invalid) { setError(invalid); return null }
    setBusy(true); setError(null)
    try {
      const items = available.filter((op) => selected.has(op.key)).map((op) => ({ key: op.key, name: nameOf(op).trim() }))
      const result = await importOpenApi({
        content, items, base_url: settings.baseUrl.trim(), group_name: settings.groupName.trim() || null, timeout: settings.timeout,
        auth: authPayload(settings), ...(settings.authType !== 'none' ? { secret: settings.secret } : {}),
      })
      setDone((s) => new Set([...s, ...result.created.map((c) => c.key)]))
      setFailures(Object.fromEntries(result.failed.map((f) => [f.key, f.detail])))
      // 失败的继续勾着：改完名字直接再点一次导入
      setSelected(new Set(result.failed.map((f) => f.key)))
      if (result.created.length) onImported()
      return result
    } catch (e) { setError(errorText(e, '导入失败')); return null } finally { setBusy(false) }
  }

  return {
    content, setContent, readFile, parse, preview, clearPreview, reset,
    settings, patchSettings: (patch: Partial<ImportSettings>) => setSettings((s) => ({ ...s, ...patch })),
    available, selected, toggle, nameOf, rename, done, failures, busy, error, setError, submit,
  }
}

export type OpenApiImport = ReturnType<typeof useOpenApiImport>
