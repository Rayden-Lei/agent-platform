import { useRef, useState } from 'react'
import { toast } from 'sonner'
import type { ConversationRow } from '../../api'
import { toPreviewText } from '../../utils/speechText'
import { fromNow } from '../../utils/time'
import InlineConfirm from '../ui/InlineConfirm'
import { confirm } from '../ui/confirm'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '../shadcn/dropdown-menu'

// 会话列表的一行（docs/15 CH-11）：不传 onRename / onTogglePin / onExport 时与改造前完全一样
// （悬停出现删除按钮）；对话页传入后多一个"更多"菜单（重命名 / 置顶 / 导出 / 删除）。
// 批量管理模式下显示勾选框，点击整行切换勾选，不再直接打开会话。
// 当前项用白底 + 极轻投影 + 左侧 2px 主色竖条，在浅底侧栏上拉出层次（深色主题同样成立）。
interface Props {
  conversation: ConversationRow
  active: boolean
  selected?: boolean
  batchMode?: boolean
  onSelect: (id: number) => void
  onToggleSelect?: (id: number) => void
  onDelete: (id: number) => void
  onRename?: (id: number, title: string) => Promise<boolean>
  onTogglePin?: (id: number, pinned: boolean) => void
  onExport?: (conversation: ConversationRow, format: 'markdown' | 'json') => void
}

const PIN_ICON = <svg width="10" height="10" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M14 2l8 8-3 1-3 7-2-2-5 5-2-2 5-5-2-2 7-3z" /></svg>

// "更多"按钮的可见性：桌面端仍随行悬停出现；键盘聚焦、菜单展开时也可见；
// 触屏没有悬停（Tailwind v4 的 hover 变体只在 hover:hover 下生效），这类设备上常显，否则重命名 / 置顶 / 导出在手机上不可达。
const MORE_BTN = 'opacity-0 transition-opacity group-hover:opacity-100 group-focus-within:opacity-100 focus-visible:opacity-100 data-[state=open]:opacity-100 [@media(hover:none)]:opacity-100 p-1 rounded shrink-0'

export default function ConversationItem({
  conversation: c, active, selected, batchMode, onSelect, onToggleSelect, onDelete, onRename, onTogglePin, onExport,
}: Props) {
  const [editing, setEditing] = useState(false)
  const [title, setTitle] = useState(c.title || '')
  // 选中"重命名"后菜单会关闭并触发焦点回收，标记一下，让下面的 onCloseAutoFocus 把焦点留给就地编辑框
  const editAfterClose = useRef(false)
  const managed = !!(onRename || onTogglePin || onExport)

  const click = () => {
    // 正在重命名时点行内别处不切换会话 / 勾选：否则编辑框会残留在一条已经不是当前的会话上
    if (editing) return
    if (batchMode) onToggleSelect?.(c.id)
    else onSelect(c.id)
  }
  const startEdit = () => {
    setTitle(c.title || '')
    editAfterClose.current = true
    setEditing(true)
  }
  const save = async () => {
    if (!onRename) return
    const next = title.trim()
    if (!next) {
      // 后端同样拒绝空标题；这里直接说原因，免得用户按了回车"没反应"
      toast.error('会话标题不能为空')
      return
    }
    const ok = await onRename(c.id, next)
    if (ok) setEditing(false)
  }
  // 菜单项不能嵌按钮，这里直接走全局确认框（与 InlineConfirm 同一个 ConfirmHost，文案拆分方式一致）
  const askDelete = async () => {
    const ok = await confirm({
      title: `确定删除会话「${c.title || '未命名会话'}」？`,
      content: '这条会话的全部消息与运行记录都会被删除。',
      okText: '删除',
      danger: true,
    })
    if (ok) onDelete(c.id)
  }

  return (
    <div
      key={c.id}
      role="button"
      tabIndex={0}
      onClick={click}
      onKeyDown={(e) => { if (e.key === 'Enter') click() }}
      data-active={active && !batchMode ? 'true' : 'false'}
      className="conv-item group relative flex shrink-0 cursor-pointer items-center gap-2.5 rounded-[10px] px-2.5 py-2 text-[13px]"
      style={{ color: active && !batchMode ? 'var(--fg)' : 'var(--fg-muted)' }}
    >
      {active && !batchMode && (
        <span className="absolute left-0 top-1/2 h-4 w-[2px] -translate-y-1/2 rounded-full" style={{ background: 'var(--accent)' }} aria-hidden="true" />
      )}
      {batchMode && (
        <input
          type="checkbox" checked={!!selected} readOnly tabIndex={-1} aria-label={`选择会话「${c.title || '未命名会话'}」`}
          className="pointer-events-none h-3.5 w-3.5 shrink-0 accent-[var(--accent)]"
        />
      )}
      <div className="min-w-0 flex-1">
        {editing ? (
          <input
            autoFocus value={title} onClick={(e) => e.stopPropagation()}
            onChange={(e) => setTitle(e.target.value)}
            onKeyDown={(e) => {
              e.stopPropagation()
              // 输入法选词时的回车不是提交（与 ChatInput 同一判断）：否则中文选词一按回车就把半截标题存了
              if (e.nativeEvent.isComposing || e.keyCode === 229) return
              if (e.key === 'Enter') void save()
              else if (e.key === 'Escape') setEditing(false)
            }}
            maxLength={100}
            aria-label="会话标题"
            className="box-border w-full rounded px-1 py-0.5 text-[12.5px] outline-none"
            style={{ background: 'var(--bg-soft-2)', border: '1px solid var(--accent)', color: 'var(--fg)' }}
          />
        ) : (
          <div className="flex items-center gap-1 truncate" style={{ fontWeight: active ? 600 : 450 }}>
            {c.pinned && <span title="已置顶" style={{ color: 'var(--accent)' }} className="shrink-0">{PIN_ICON}</span>}
            <span className="truncate">{c.title || '未命名会话'}</span>
          </div>
        )}
        <div className="mt-0.5 flex min-w-0 items-center gap-1.5 text-[11px]" style={{ color: 'var(--fg-subtle)' }}>
          <span className="truncate">
            {toPreviewText(c.last_message_preview ?? '') || (c.message_count > 0 ? `${c.message_count} 条消息` : '新会话')}
          </span>
          <span className="shrink-0" aria-hidden="true" style={{ opacity: 0.55 }}>·</span>
          <span className="shrink-0">{fromNow(c.updated_at)}</span>
        </div>
      </div>

      {!batchMode && !editing && !managed && (
        <InlineConfirm
          message={`确定删除会话「${c.title || '未命名会话'}」？这条会话的全部消息与运行记录都会被删除。`}
          confirmLabel="删除"
          danger
          onConfirm={() => onDelete(c.id)}
        >
          <button
            type="button"
            title="删除会话"
            aria-label="删除会话"
            className="relative shrink-0 rounded p-1 opacity-0 transition-opacity after:absolute after:-inset-2 after:content-[''] group-hover:opacity-100"
            style={{ color: 'var(--danger, #DC2626)' }}
          >
            <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><path d="M3 6h18M8 6V4h8v2M19 6l-1 14H6L5 6" /></svg>
          </button>
        </InlineConfirm>
      )}

      {!batchMode && managed && !editing && (
        // 菜单用 Radix 的 Portal 渲染到 body：会话列表是 overflow-y-auto 的滚动容器，
        // 手写的 absolute 弹层在靠下的会话上会被裁掉。菜单项、键盘操作与 Esc 关闭都由 Radix 提供。
        <DropdownMenu modal={false}>
          <DropdownMenuTrigger asChild>
            <button
              type="button" title="更多操作" aria-label="更多操作"
              onClick={(e) => e.stopPropagation()}
              onKeyDown={(e) => e.stopPropagation()}
              className={MORE_BTN}
              style={{ color: 'var(--fg-muted)' }}
            >
              <svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><circle cx="5" cy="12" r="1.6" /><circle cx="12" cy="12" r="1.6" /><circle cx="19" cy="12" r="1.6" /></svg>
            </button>
          </DropdownMenuTrigger>
          <DropdownMenuContent
            align="end" sideOffset={4} className="w-40 text-[12.5px]"
            // 菜单渲染在 Portal 里，React 事件仍按组件树冒泡到整行；不拦住会把"点菜单项"当成"打开会话"
            onClick={(e) => e.stopPropagation()}
            onCloseAutoFocus={(e) => {
              if (!editAfterClose.current) return
              editAfterClose.current = false
              e.preventDefault()
            }}
          >
            {onRename && <DropdownMenuItem onSelect={startEdit}>重命名</DropdownMenuItem>}
            {onTogglePin && (
              <DropdownMenuItem onSelect={() => onTogglePin(c.id, !c.pinned)}>
                {c.pinned ? '取消置顶' : '置顶'}
              </DropdownMenuItem>
            )}
            {onExport && (
              <>
                <DropdownMenuItem onSelect={() => onExport(c, 'markdown')}>导出 Markdown</DropdownMenuItem>
                <DropdownMenuItem onSelect={() => onExport(c, 'json')}>导出 JSON</DropdownMenuItem>
              </>
            )}
            <DropdownMenuItem variant="destructive" onSelect={() => void askDelete()}>删除</DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      )}
    </div>
  )
}
