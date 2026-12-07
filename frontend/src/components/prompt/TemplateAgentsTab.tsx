import { useState } from 'react'
import { toast } from 'sonner'
import { Checkbox } from '@/components/shadcn/checkbox'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/shadcn/tooltip'
import { syncPromptTemplateAgents, type PromptTemplateRow, type TemplateAgentRow } from '../../api'
import { errorText } from '../../utils/errors'
import Button from '../ui/Button'
import Badge from '../ui/Badge'
import ErrorState from '../common/ErrorState'
import ResourceLink from '../common/ResourceLink'
import StatusTag from '../common/StatusTag'
import EmptyState from '../common/EmptyState'

// 模板抽屉的「绑定智能体」页签：标出用旧版的智能体，勾选后一键把模板当前版本同步到它们的草稿。
// 只改草稿，线上版本不动；同步后刷新列表（成功的会变回当前版本，失败的仍是旧版可重试）。
interface Props { template: PromptTemplateRow; agents: TemplateAgentRow[] | null; error: string | null; onReload: () => void }

export default function TemplateAgentsTab({ template, agents, error, onReload }: Props) {
  const [selected, setSelected] = useState<number[]>([])
  const [syncing, setSyncing] = useState(false)
  const rows = agents ?? []
  const outdatedIds = rows.filter((a) => a.outdated).map((a) => a.id)
  const allSelected = outdatedIds.length > 0 && outdatedIds.every((id) => selected.includes(id))
  const toggle = (id: number) => setSelected((s) => (s.includes(id) ? s.filter((x) => x !== id) : [...s, id]))
  const toggleAll = () => setSelected(allSelected ? [] : outdatedIds)

  const sync = async () => {
    if (!selected.length) return
    setSyncing(true)
    try {
      const result = await syncPromptTemplateAgents(template.id, selected)
      const names = new Map(rows.map((a) => [a.id, a.name]))
      if (result.failed.length) {
        const detail = result.failed.map((f) => `${names.get(f.id) ?? `#${f.id}`}：${f.detail}`).join('；')
        toast.warning(`已同步 ${result.succeeded.length} 个，需发布后对外生效；失败 ${result.failed.length} 个 —— ${detail}`)
      } else {
        toast.success(`已同步 ${result.succeeded.length} 个，需发布后对外生效`)
      }
      setSelected([])
      onReload()
    } catch (e) {
      toast.error(errorText(e, '同步失败'))
    } finally {
      setSyncing(false)
    }
  }

  if (error) return <ErrorState compact message={error} onRetry={onReload} />
  if (!rows.length) return <EmptyState description="没有智能体绑定该模板；在智能体表单里打开「使用模板」即可" />

  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-[12.5px] text-muted-foreground">智能体保存草稿时按模板当前版本渲染；勾选「旧版」同步到草稿，发布后才对外生效。</span>
        <span className="ml-auto flex items-center gap-2">
          {outdatedIds.length > 0 && (
            <Button size="sm" variant="ghost" disabled={syncing} onClick={toggleAll}>
              {allSelected ? '取消全选' : `全选旧版（${outdatedIds.length}）`}
            </Button>
          )}
          <Button size="sm" variant="primary" disabled={syncing || !selected.length} onClick={sync}>
            {syncing ? '同步中…' : `同步到所选智能体${selected.length ? `（${selected.length}）` : ''}`}
          </Button>
        </span>
      </div>
      <div className="flex flex-col gap-1.5">
        {rows.map((a) => (
          <span key={a.id} className="flex flex-wrap items-center gap-1.5">
            {a.outdated ? (
              <Checkbox checked={selected.includes(a.id)} disabled={syncing} onCheckedChange={() => toggle(a.id)} aria-label={`选择 ${a.name}`} />
            ) : (
              <span className="inline-block size-4 shrink-0" />
            )}
            <ResourceLink type="agent" id={a.id} name={a.name} showIcon /> <StatusTag domain="agent" value={a.status} />
            {a.prompt_template_version !== null && <Badge>v{a.prompt_template_version}</Badge>}
            {a.outdated && (
              <Tooltip>
                <TooltipTrigger asChild>
                  <span><Badge tone="warning">旧版</Badge></span>
                </TooltipTrigger>
                <TooltipContent>草稿用的是旧模板版本，勾选后可一键同步，发布后生效</TooltipContent>
              </Tooltip>
            )}
          </span>
        ))}
      </div>
    </div>
  )
}
