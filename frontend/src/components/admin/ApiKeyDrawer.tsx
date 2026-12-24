import { Link } from 'react-router-dom'
import Notice from '../common/Notice'
import type { ApiKeyRow, ApiKeyScopeItem } from '../../api'
import type { ResourceType } from '../../constants/resources'
import ResourceLink from '../common/ResourceLink'
import StatusTag from '../common/StatusTag'
import TimeCell from '../common/TimeCell'
import Drawer from '../ui/Drawer'
import Button from '../ui/Button'
import { InfoItem, InfoList } from '../ui/InfoList'
import { ExpiredBadge, QuotaCell } from './apiKeyCells'
import ApiKeyUsage from './ApiKeyUsage'
import { formatDateTime } from '../../utils/time'

// API Key 详情抽屉：授权范围、配额与用量、有效期、来源白名单全文、限速、归属与时间；密钥本身不可再查看。
interface Props {
  apiKey: ApiKeyRow | null
  onClose: () => void
  onEdit: (k: ApiKeyRow) => void
  onRotate: (k: ApiKeyRow) => void
}

// 授权的资源逐个给跳转链接；已删除的资源没有详情可跳，标"已删除"
function ScopeList({ type, items }: { type: ResourceType; items: ApiKeyScopeItem[] }) {
  if (!items.length) return <span className="text-muted-foreground">无</span>
  return (
    <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
      {items.map((x) => (x.name === null
        ? <span key={x.id} className="rounded-full bg-secondary px-2 py-[1px] text-[11.5px] text-muted-foreground">已删除 #{x.id}</span>
        : <ResourceLink key={x.id} type={type} id={x.id} name={x.name} showIcon />))}
    </span>
  )
}

export default function ApiKeyDrawer({ apiKey: k, onClose, onEdit, onRotate }: Props) {
  return (
    <Drawer
      open={!!k}
      width={720}
      title={k ? `API Key：${k.name}` : ''}
      onClose={onClose}
      extra={k && (
        <span className="flex items-center gap-2">
          <Button variant="secondary" onClick={() => onRotate(k)}>轮换密钥</Button>
          <Button variant="primary" onClick={() => onEdit(k)}>{k.is_expired ? '改有效期' : '编辑'}</Button>
        </span>
      )}
    >
      {k && (
        <div className="flex flex-col gap-4">
          {!k.agent_ids.length && !k.workflow_ids.length && !k.kb_ids.length && (
            <Notice title="这个 Key 没有授权任何资源，调用一律被拒">它是作用域上线（2026-10-05）之前建的；点右上角“编辑”授权要调用的智能体或工作流后即可使用。</Notice>
          )}

          <section className="flex flex-col gap-2">
            <h3 className="m-0 text-[13px] font-semibold text-foreground">授权范围</h3>
            <InfoList>
              <InfoItem label="可调用的智能体" wide><ScopeList type="agent" items={k.scope.agents} /></InfoItem>
              <InfoItem label="可运行的工作流" wide><ScopeList type="workflow" items={k.scope.workflows} /></InfoItem>
              <InfoItem label="检索放行的知识库" wide><ScopeList type="kb" items={k.scope.knowledge_bases} /></InfoItem>
            </InfoList>
          </section>

          <InfoList>
            <InfoItem label="Key 前缀"><span className="font-mono">{k.key_prefix}…</span></InfoItem>
            <InfoItem label="状态">
              <span className="inline-flex items-center gap-1.5">
                <StatusTag domain="enabled" value={k.is_enabled} />
                {k.is_expired && <ExpiredBadge expiresAt={k.expires_at} />}
              </span>
            </InfoItem>
            <InfoItem label="有效期">
              {k.expires_at
                ? <span className="inline-flex items-center gap-1.5">
                    <span className={k.is_expired ? 'text-destructive' : undefined}>{formatDateTime(k.expires_at)}</span>
                    <span className="text-[12px] text-muted-foreground">（{k.is_expired ? '已过期' : '到期后自动拒绝调用'}）</span>
                  </span>
                : <span className="text-muted-foreground">永不过期</span>}
            </InfoItem>
            <InfoItem label="配额 / 已用"><QuotaCell used={k.used} quota={k.quota} /></InfoItem>
            <InfoItem label="每分钟限速">{k.rate_limit_per_minute === 0 ? '服务端默认' : k.rate_limit_per_minute}</InfoItem>
            <InfoItem label="归属">{k.username || '-'}</InfoItem>
            <InfoItem label="最后使用"><TimeCell value={k.last_used_at} /></InfoItem>
            <InfoItem label="创建时间"><TimeCell value={k.created_at} /></InfoItem>
          </InfoList>

          <ApiKeyUsage keyId={k.id} />

          <section className="flex flex-col gap-2">
            <h3 className="m-0 text-[13px] font-semibold text-foreground">
              允许的来源 IP（{k.allowed_ips.length ? k.allowed_ips.length + ' 条' : '不限制'}）
            </h3>
            {k.allowed_ips.length ? (
              <div className="flex flex-wrap gap-1.5">
                {k.allowed_ips.map((ip) => (
                  <span key={ip} className="rounded-full bg-secondary px-2 py-[1px] font-mono text-[11.5px] text-foreground">{ip}</span>
                ))}
              </div>
            ) : (
              <p className="m-0 text-[13px] text-muted-foreground">任何来源都可使用；建议生产环境限定 CIDR</p>
            )}
          </section>

          {k.is_expired && (
            <Notice tone="error" title="这个 Key 已过期，调用会被拒绝">
              到期后每次调用返回 401「API Key 已过期」，且不消耗配额。点右上角"改有效期"选一个未来时间，或清除有效期改为永不过期即可恢复；
              已经泄露的话请直接"轮换密钥"，旧明文会立即失效。
            </Notice>
          )}

          <p className="m-0 text-[12px] leading-relaxed text-muted-foreground">
            密钥明文只在生成时显示一次，无法找回；泄露时请点"轮换密钥"换一把（旧明文立即失效、其余设置与累计用量不变），
            或删除后重新生成。通过该 Key 发起的运行在
            <Link to="/runs?source=api_key" className="text-primary hover:underline">运行记录</Link>
            里按"API Key"来源筛选。
          </p>
        </div>
      )}
    </Drawer>
  )
}
