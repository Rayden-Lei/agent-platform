import { ArrowLeft, Blocks, ClipboardCheck, Play } from 'lucide-react'
import { Input } from '@/components/shadcn/input'
import Button from '../../components/ui/Button'
import EditorPublishBar from '../../components/workflows/EditorPublishBar'
import { ChecklistBadge } from './ChecklistPanel'
import type { PublishState } from './useWorkflowDraft'

// 工作流编辑器顶栏：返回、（移动端）节点库入口、名称与描述、检查清单、保存 / 发布。从 WorkflowEditor 拆出，状态都在页面里
interface Props {
  isNew: boolean
  isMobile: boolean
  name: string
  description: string
  onNameChange: (v: string) => void
  onDescriptionChange: (v: string) => void
  onBack: () => void // 页面传入的是带未保存拦截的跳转（2026-09-25 前直接跳走，改动静默丢失）
  onOpenPalette: () => void
  publishState: PublishState
  saving: boolean
  publishing: boolean
  onOpenDebug: () => void
  onPublish: () => void
  onSave: () => void
  // 检查清单（docs/15 WF-03）：徽标显示错误数 / 警告数
  checklistErrorCount: number
  checklistWarningCount: number
  onOpenChecklist: () => void
}

export default function EditorHeader(p: Props) {
  return (
    // 手机上一行放不下：名称一行、按钮一行（此前按钮盖住返回与节点库入口，点不到）
    <div className="mb-3 flex shrink-0 items-center justify-between gap-x-3 gap-y-2 rounded-xl border border-border bg-card px-3.5 py-2.5 max-md:flex-wrap">
      <div className="flex min-w-0 items-center gap-2 max-md:w-full">
        <Button variant="secondary" size="sm" icon={<ArrowLeft />} onClick={p.onBack}>
          {p.isMobile ? null : '返回'}
        </Button>
        {p.isMobile && <Button variant="secondary" size="sm" icon={<Blocks />} onClick={p.onOpenPalette}>节点</Button>}
        <Input
          value={p.name}
          onChange={(e) => p.onNameChange(e.target.value)}
          placeholder="工作流名称"
          aria-label="工作流名称"
          className="h-8 min-w-0 text-[13.5px] max-md:flex-1 md:w-[220px]"
        />
        {!p.isMobile && (
          <Input
            value={p.description}
            onChange={(e) => p.onDescriptionChange(e.target.value)}
            placeholder="描述（可选，列表与详情页显示）"
            aria-label="描述"
            className="h-8 text-[13.5px]"
            style={{ width: 320 }}
          />
        )}
      </div>
      <div className="flex shrink-0 items-center gap-2">
        {/* 检查清单（docs/15 WF-03）：徽标给出错误 / 警告数，点开逐项定位 */}
        <Button
          variant="secondary"
          size="md"
          icon={<ClipboardCheck />}
          onClick={p.onOpenChecklist}
          title="检查清单：图完整性问题（缺开始 / 结束节点、必填项没填、引用的对象没了）"
        >
          {p.isMobile ? <span className="sr-only">检查清单</span> : '检查清单'}
          <ChecklistBadge errorCount={p.checklistErrorCount} warningCount={p.checklistWarningCount} />
        </Button>
        {/* 桌面端右栏有「调试」页签，手机上没有右栏，从这里进 */}
        {p.isMobile && <Button variant="secondary" size="md" icon={<Play />} onClick={p.onOpenDebug}>调试</Button>}
        <EditorPublishBar
          isNew={p.isNew}
          publishedVersion={p.publishState.publishedVersion}
          hasUnpublished={p.publishState.hasUnpublished}
          saving={p.saving}
          publishing={p.publishing}
          onPublish={p.onPublish}
          onSave={p.onSave}
        />
      </div>
    </div>
  )
}
