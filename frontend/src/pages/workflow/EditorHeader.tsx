import { ArrowLeft, Blocks } from 'lucide-react'
import { Input } from '@/components/shadcn/input'
import Button from '../../components/ui/Button'
import EditorPublishBar from '../../components/workflows/EditorPublishBar'
import type { PublishState } from './useWorkflowDraft'

// 工作流编辑器顶栏：返回、（移动端）节点库入口、名称与描述、保存 / 发布。从 WorkflowEditor 拆出，状态都在页面里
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
  testing: boolean
  onPublish: () => void
  onSave: () => void
}

export default function EditorHeader(p: Props) {
  return (
    <div className="mb-3 flex shrink-0 items-center justify-between gap-3 rounded-xl border border-border bg-card px-3.5 py-2.5">
      <div className="flex min-w-0 items-center gap-2">
        <Button variant="secondary" size="sm" icon={<ArrowLeft />} onClick={p.onBack}>
          {p.isMobile ? null : '返回'}
        </Button>
        {p.isMobile && <Button variant="secondary" size="sm" icon={<Blocks />} onClick={p.onOpenPalette}>节点</Button>}
        <Input
          value={p.name}
          onChange={(e) => p.onNameChange(e.target.value)}
          placeholder="工作流名称"
          aria-label="工作流名称"
          className="h-8 text-[13.5px]"
          style={{ width: p.isMobile ? 130 : 220 }}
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
      <EditorPublishBar
        isNew={p.isNew}
        publishedVersion={p.publishState.publishedVersion}
        hasUnpublished={p.publishState.hasUnpublished}
        saving={p.saving}
        publishing={p.publishing}
        testing={p.testing}
        onPublish={p.onPublish}
        onSave={p.onSave}
      />
    </div>
  )
}
