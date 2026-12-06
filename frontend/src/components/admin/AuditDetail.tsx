import JsonView from '../common/JsonView'

// 审计详情：detail.changes 用"字段 / 修改前 / 修改后"小表格（用户增删改等），其余键仍按 JSON 展示。
type Change = { before?: unknown; after?: unknown }

function display(value: unknown): string {
  if (value === null || value === undefined) return '—'
  if (typeof value === 'string') return value
  if (typeof value === 'boolean') return value ? '是' : '否'
  try { return JSON.stringify(value) } catch { return String(value) }
}

export default function AuditDetail({ detail }: { detail: Record<string, unknown> }) {
  const raw = detail?.changes
  const changes = raw && typeof raw === 'object' && !Array.isArray(raw) ? (raw as Record<string, Change>) : null
  if (!changes) return <JsonView title="详情" value={detail} maxHeight={320} />

  const rest: Record<string, unknown> = { ...detail }
  delete rest.changes
  return (
    <div className="flex flex-col gap-3">
      <div className="overflow-x-auto">
        <table className="w-full text-[13px]">
          <thead>
            <tr className="text-left text-muted-foreground">
              <th className="pb-1 pr-3 font-medium">字段</th>
              <th className="pb-1 pr-3 font-medium">修改前</th>
              <th className="pb-1 font-medium">修改后</th>
            </tr>
          </thead>
          <tbody>
            {Object.entries(changes).map(([field, change]) => (
              <tr key={field} className="border-t border-border align-top">
                <td className="py-1 pr-3 font-medium">{field}</td>
                <td className="break-all py-1 pr-3">{display(change?.before)}</td>
                <td className="break-all py-1">{display(change?.after)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {Object.keys(rest).length > 0 && <JsonView title="其余详情" value={rest} maxHeight={240} />}
    </div>
  )
}
