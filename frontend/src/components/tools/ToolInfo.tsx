import { useMemo } from 'react'
import { toast } from 'sonner'
import { Copy } from 'lucide-react'
import { getTool, type ToolRow } from '../../api'
import { useAsyncData } from '../../hooks/useAsyncData'
import Button from '../ui/Button'
import Badge from '../ui/Badge'
import { InfoItem, InfoList } from '../ui/InfoList'
import ErrorState from '../common/ErrorState'
import ResourceLink from '../common/ResourceLink'
import StatusTag from '../common/StatusTag'
import TimeCell from '../common/TimeCell'
import { LOCATION_LABEL, PARAM_TYPE_LABEL, rowsFromConfig } from './toolParams'

// 工具抽屉的「详情」页签：请求配置、鉴权（只显示方式与是否已配置，凭据不回显）、参数声明表、绑定它的智能体。
// 请求头里已不允许放凭据（保存时 422），所以直接显示值
const AUTH_LABEL: Record<string, string> = { bearer: 'Bearer Token', api_key: 'API Key', basic: 'Basic' }
function authText(tool: ToolRow) {
  const auth = tool.auth
  if (!auth || auth.type === 'none') return <span className="text-muted-foreground">不需要</span>
  const where = auth.type === 'api_key' ? `（${auth.location === 'query' ? '查询参数' : '请求头'} ${auth.name}）` : ''
  return (
    <span className="inline-flex flex-wrap items-center gap-1.5">
      {AUTH_LABEL[auth.type] ?? auth.type}{where}
      {auth.has_secret ? <Badge tone="success">凭据已配置</Badge> : <Badge tone="danger">缺少凭据</Badge>}
    </span>
  )
}

export default function ToolInfo({ tool }: { tool: ToolRow }) {
  const detail = useAsyncData(() => getTool(tool.id), [tool.id], { errorText: '加载工具详情失败' })
  const rows = useMemo(() => rowsFromConfig(tool.config), [tool.config])
  const headerNames = Object.keys(tool.config?.headers || {})
  const copyUrl = (url: string) => navigator.clipboard?.writeText(url).then(() => toast.success('已复制'))

  return (
    <div className="flex flex-col gap-4">
      <InfoList>
        <InfoItem label="类型"><StatusTag domain="toolType" value={tool.type} /></InfoItem>
        <InfoItem label="状态"><StatusTag domain="enabled" value={tool.is_enabled} /></InfoItem>
        {tool.group_name && <InfoItem label="分组" wide>{tool.group_name}</InfoItem>}
        <InfoItem label="描述" wide>{tool.description}</InfoItem>
        {tool.type === 'mcp' && (
          <>
            <InfoItem label="来源服务器" wide>
              {tool.mcp_server_id && tool.mcp_server_name ? (
                <span className="inline-flex items-center gap-1.5">
                  <ResourceLink type="mcp_server" id={tool.mcp_server_id} name={tool.mcp_server_name} showIcon />
                  <span className="text-[12px] text-muted-foreground">地址、凭据与白名单都在连接器那一行上</span>
                </span>
              ) : (
                <Badge tone="danger">来源服务器已删除：该工具不会再被调用</Badge>
              )}
            </InfoItem>
            <InfoItem label="远端工具名" wide>
              <code className="break-all text-[12.5px]">{tool.remote_name || '-'}</code>
            </InfoItem>
            {(tool.config?.schema_notes as string[] | undefined)?.length ? (
              <InfoItem label="参数降级说明" wide>
                <span className="flex flex-col gap-1">
                  {(tool.config.schema_notes as string[]).map((n) => <Badge key={n} tone="warning">{n}</Badge>)}
                </span>
              </InfoItem>
            ) : null}
          </>
        )}
        {tool.type === 'http' && (
          <>
            <InfoItem label="请求" wide>
              <span className="flex items-center gap-1.5">
                <Badge tone="info">{(tool.config?.method || 'POST').toUpperCase()}</Badge>
                <code className="min-w-0 break-all text-[12.5px]">{tool.config?.url || '-'}</code>
                {/* 回调里重新判空：JSX 条件渲染不会把窄化带进闭包，这里判一次才拿得到 string */}
                {tool.config?.url && (
                  <Button size="sm" variant="ghost" aria-label="复制请求地址" onClick={() => { const url = tool.config.url; if (url) copyUrl(url) }}>
                    <Copy className="size-3.5" />
                  </Button>
                )}
              </span>
            </InfoItem>
            <InfoItem label="请求头" wide>
              {headerNames.length ? (
                <span className="flex flex-wrap gap-1">
                  {headerNames.map((h) => <Badge key={h}>{h}: {tool.config?.headers?.[h]}</Badge>)}
                </span>
              ) : <span className="text-muted-foreground">无</span>}
            </InfoItem>
            <InfoItem label="鉴权" wide>{authText(tool)}</InfoItem>
          </>
        )}
        <InfoItem label="超时">{`${tool.timeout} 秒`}</InfoItem>
        <InfoItem label="绑定智能体">{tool.agents_count}</InfoItem>
        <InfoItem label="创建人">{tool.created_by_username || '-'}</InfoItem>
        <InfoItem label="更新时间"><TimeCell value={tool.updated_at} /></InfoItem>
      </InfoList>

      {(tool.type === 'http' || tool.type === 'mcp') && (
        <div className="flex flex-col gap-2">
          <span className="text-[13px] font-medium">
            参数声明（{rows.length}）
            {tool.type === 'mcp' && <span className="ml-1 font-normal text-muted-foreground">由远端 inputSchema 同步生成，改不了</span>}
          </span>
          {rows.length ? (
            <div className="overflow-hidden rounded-lg border border-border">
              <table className="w-full border-collapse text-[13px]">
                <thead className="bg-secondary">
                  <tr>
                    <th className="w-[160px] px-2 py-1.5 text-left text-[12px] font-medium text-muted-foreground">参数</th>
                    <th className="w-[100px] px-2 py-1.5 text-left text-[12px] font-medium text-muted-foreground">类型与位置</th>
                    <th className="px-2 py-1.5 text-left text-[12px] font-medium text-muted-foreground">说明</th>
                    <th className="w-[200px] px-2 py-1.5 text-left text-[12px] font-medium text-muted-foreground">枚举</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r) => (
                    <tr key={r.key} className="border-t border-border align-top">
                      <td className="px-2 py-1.5 break-all">
                        {r.name}{r.required && <span className="text-destructive"> *</span>}
                        {r.remoteName && <span className="block text-[12px] text-muted-foreground">发送为 {r.remoteName}</span>}
                      </td>
                      <td className="px-2 py-1.5">
                        {PARAM_TYPE_LABEL[r.type]}
                        {r.location && <span className="block text-[12px] text-muted-foreground">{LOCATION_LABEL[r.location]}</span>}
                      </td>
                      <td className="px-2 py-1.5">{r.description || '-'}</td>
                      <td className="px-2 py-1.5">
                        {r.enumText
                          ? <span className="flex flex-wrap gap-1">{r.enumText.split(',').map((x) => <Badge key={x}>{x}</Badge>)}</span>
                          : '-'}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div><Badge tone="warning">未声明参数：模型只能以空参数调用，建议补充声明</Badge></div>
          )}
        </div>
      )}

      <div className="flex flex-col gap-2">
        <span className="text-[13px] font-medium">绑定它的智能体（{tool.agents_count}）</span>
        {detail.error ? <ErrorState compact message={detail.error} onRetry={() => detail.reload()} /> : detail.data?.agents.length ? (
          <div className="flex flex-col gap-1.5">
            {detail.data.agents.map((a) => (
              <span key={a.id} className="flex items-center gap-1.5">
                <ResourceLink type="agent" id={a.id} name={a.name} showIcon /> <StatusTag domain="agent" value={a.status} />
              </span>
            ))}
          </div>
        ) : <span className="text-[13px] text-muted-foreground">{detail.loading ? '加载中…' : '没有智能体绑定该工具'}</span>}
      </div>

      {!tool.is_enabled && <div><Badge tone="warning">已停用：智能体对话不会带上该工具，工作流工具节点会直接失败</Badge></div>}
    </div>
  )
}
