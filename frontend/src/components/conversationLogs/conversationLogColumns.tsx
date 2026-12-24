import type { MouseEvent, ReactNode } from 'react'
import type { ConversationLogRow } from '../../api'
import ResourceLink from '../common/ResourceLink'
import StatusTag from '../common/StatusTag'
import TimeCell from '../common/TimeCell'
import Button from '../ui/Button'
import type { DataColumn } from '../table/DataTable'

interface Options {
  onOpen: (row: ConversationLogRow) => void
  onPickUser: (userId: number) => void
  onPickEndUser: (endUser: string) => void
}

// 点名字即按它筛选。行点击是"打开会话"（会写审计），这里必须拦住冒泡
function PickButton({ title, onPick, children }: { title: string; onPick: () => void; children: ReactNode }) {
  return (
    <button
      type="button"
      title={title}
      onClick={(e: MouseEvent) => { e.stopPropagation(); onPick() }}
      className="block max-w-full truncate rounded text-left text-[13px] text-foreground hover:underline"
    >
      {children}
    </button>
  )
}

// 谁在问：界面会话是登录用户本人；API Key 与公开分享的会话归属在 Key 归属人 / 分享创建者名下，
// 真正的提问者是终端用户 / 访客，所以优先显示后者，归属放第二行
function Asker({ row, onPickUser, onPickEndUser }: { row: ConversationLogRow } & Omit<Options, 'onOpen'>) {
  const owner = row.username || `用户 #${row.user_id}`
  if (row.channel === 'ui') return <PickButton title="只看此人的会话" onPick={() => onPickUser(row.user_id)}>{owner}</PickButton>
  const via = row.channel === 'api' ? `Key：${row.api_key_name || '已删除'}` : `分享人：${owner}`
  // 分享链接设为"仅登录可用"时访客就是登录用户本人，没有访客 id
  if (!row.end_user && row.channel === 'share') return <PickButton title="只看此人的会话" onPick={() => onPickUser(row.user_id)}>{owner}</PickButton>
  return (
    <div className="flex min-w-0 flex-col">
      {row.end_user
        ? <PickButton title={`只看此终端用户的会话：${row.end_user}`} onPick={() => onPickEndUser(row.end_user as string)}>{row.end_user}</PickButton>
        : <span className="text-[13px] text-muted-foreground">未标识终端用户</span>}
      <span className="truncate text-[11.5px] text-muted-foreground" title={via}>{via}</span>
    </div>
  )
}

export function buildConversationLogColumns({ onOpen, ...pickers }: Options): DataColumn<ConversationLogRow>[] {
  return [
    {
      key: 'title', header: '会话', primary: true,
      cell: (r) => <span className="block max-w-[420px] truncate text-[13.5px]" title={r.title || undefined}>{r.title || '未命名会话'}</span>,
    },
    { key: 'channel', header: '渠道', width: 100, cell: (r) => <StatusTag domain="conversationChannel" value={r.channel} /> },
    { key: 'asker', header: '提问者', width: 190, cell: (r) => <Asker row={r} {...pickers} /> },
    {
      key: 'target', header: '对话对象', width: 190,
      cell: (r) => (
        <div className="flex min-w-0 flex-col items-start">
          {r.target_id ? <ResourceLink type={r.kind} id={r.target_id} name={r.target_name} /> : <span className="text-muted-foreground">-</span>}
          <span className="text-[11.5px] text-muted-foreground"><StatusTag domain="conversationKind" value={r.kind} /></span>
        </div>
      ),
    },
    {
      key: 'message_count', header: '消息数', width: 80, align: 'right', hideOnMobile: true,
      cell: (r) => <span className="text-[13px] tabular-nums">{r.message_count}</span>,
    },
    { key: 'created_at', header: '创建时间', width: 160, hideOnMobile: true, cell: (r) => <TimeCell value={r.created_at} /> },
    { key: 'updated_at', header: '最近活跃', width: 160, cell: (r) => <TimeCell value={r.updated_at} /> },
    {
      // 整行可点，但行不能用键盘聚焦，留一个按钮作为键盘与读屏的入口
      key: 'op', header: '', width: 70, align: 'right', pinRight: true,
      cell: (r) => <Button size="sm" variant="ghost" onClick={(e) => { e.stopPropagation(); onOpen(r) }}>查看</Button>,
    },
  ]
}
