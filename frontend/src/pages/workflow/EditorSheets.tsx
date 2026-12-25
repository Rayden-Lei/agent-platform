import type { DragEvent, ReactNode } from 'react'
import { Sheet, SheetContent, SheetHeader, SheetTitle } from '@/components/shadcn/sheet'
import type { WorkflowIssue } from '../../api'
import ChecklistPanel from './ChecklistPanel'
import { PaletteList } from './palette'

// 编辑器的三个抽屉：手机上的节点库与配置面板（桌面端它们是左右两栏），以及检查清单。从 WorkflowEditor 拆出，状态都在页面里。
interface Props {
  isMobile: boolean
  showPalette: boolean
  onClosePalette: () => void
  onDragStart: (event: DragEvent<HTMLDivElement>, type: string) => void
  onAdd: (type: string) => void
  configTitle: string | null // 选中了节点或连线才有；为空时配置抽屉关着
  config: ReactNode
  onCloseConfig: () => void
  checklistOpen: boolean
  onChecklistOpenChange: (open: boolean) => void
  checklist: { errors: WorkflowIssue[]; warnings: WorkflowIssue[]; error: string | null; loading: boolean }
  onLocate: (nodeId: string) => void
}

const TITLE = 'text-[14px]'

export default function EditorSheets(p: Props) {
  return (
    <>
      <Sheet open={p.isMobile && p.showPalette} onOpenChange={(open) => { if (!open) p.onClosePalette() }}>
        <SheetContent side="left" className="w-[220px] p-4">
          <SheetHeader className="p-0"><SheetTitle className={TITLE}>节点库</SheetTitle></SheetHeader>
          <div className="mt-3">
            <PaletteList onDragStart={p.onDragStart} onAdd={(t) => { p.onAdd(t); p.onClosePalette() }} />
          </div>
        </SheetContent>
      </Sheet>

      <Sheet open={p.isMobile && !!p.configTitle} onOpenChange={(open) => { if (!open) p.onCloseConfig() }}>
        <SheetContent side="bottom" className="h-[75%] p-4">
          <SheetHeader className="p-0"><SheetTitle className={TITLE}>{p.configTitle}</SheetTitle></SheetHeader>
          <div className="mt-3 min-h-0 flex-1 overflow-auto">{p.config}</div>
        </SheetContent>
      </Sheet>

      <Sheet open={p.checklistOpen} onOpenChange={p.onChecklistOpenChange}>
        <SheetContent side="right" className="w-[380px] p-4">
          <SheetHeader className="p-0"><SheetTitle className={TITLE}>检查清单</SheetTitle></SheetHeader>
          <div className="mt-3 min-h-0 flex-1 overflow-auto">
            <ChecklistPanel {...p.checklist} onLocate={p.onLocate} />
          </div>
        </SheetContent>
      </Sheet>
    </>
  )
}
