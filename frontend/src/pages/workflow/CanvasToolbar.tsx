import type { ReactNode } from 'react'
import { Panel } from '@xyflow/react'
import { CopyPlus, Redo2, StickyNote, Undo2, Workflow } from 'lucide-react'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/shadcn/tooltip'

// 画布左上角的工具条：撤销、重做、复制选中、自动整理、添加注释。快捷键写在提示里（useCanvasShortcuts）。
const MOD = /Mac|iPhone|iPad/.test(navigator.platform) ? '⌘' : 'Ctrl+'

interface Props {
  canUndo: boolean
  canRedo: boolean
  canDuplicate: boolean
  onUndo: () => void
  onRedo: () => void
  onDuplicate: () => void
  onArrange: () => void
  onAddNote: () => void
}

function ToolButton({ label, shortcut, icon, disabled, onClick }: { label: string; shortcut?: string; icon: ReactNode; disabled?: boolean; onClick: () => void }) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <button
          type="button"
          aria-label={label}
          disabled={disabled}
          onClick={onClick}
          className="flex size-8 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:pointer-events-none disabled:opacity-35 [&>svg]:size-4"
        >
          {icon}
        </button>
      </TooltipTrigger>
      <TooltipContent>{label}{shortcut ? `（${MOD}${shortcut}）` : ''}</TooltipContent>
    </Tooltip>
  )
}

export default function CanvasToolbar(p: Props) {
  return (
    <Panel position="top-left" className="flex items-center gap-0.5 rounded-lg border border-border bg-card p-0.5 shadow-sm">
      <ToolButton label="撤销" shortcut="Z" icon={<Undo2 />} disabled={!p.canUndo} onClick={p.onUndo} />
      <ToolButton label="重做" shortcut="Shift+Z" icon={<Redo2 />} disabled={!p.canRedo} onClick={p.onRedo} />
      <span className="mx-0.5 h-4 w-px bg-border" />
      <ToolButton label="复制选中的节点" shortcut="D" icon={<CopyPlus />} disabled={!p.canDuplicate} onClick={p.onDuplicate} />
      <ToolButton label="自动整理" icon={<Workflow />} onClick={p.onArrange} />
      <ToolButton label="添加注释" icon={<StickyNote />} onClick={p.onAddNote} />
    </Panel>
  )
}
