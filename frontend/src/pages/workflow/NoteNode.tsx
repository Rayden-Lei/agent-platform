import { useState } from 'react'
import { NodeResizer, useReactFlow, type NodeProps } from '@xyflow/react'
import { StickyNote, Trash2 } from 'lucide-react'
import type { FlowNodeType } from './palette'

// 画布注释（docs/15 WF-20）：给看图的人写说明，不参与执行。拖顶上那条移动，框里直接打字，选中后拖边缘改大小。
// 只读预览里节点都不可选（selectable=false），那时只显示文字。
const NOTE_TEXT_MAX = 1000 // 与后端 validation.NOTE_TEXT_MAX 一致
const BODY = 'min-h-0 flex-1 whitespace-pre-wrap break-words px-2 pb-2 text-[12px] leading-relaxed text-foreground'

export default function NoteNode({ id, data, selected, selectable }: NodeProps<FlowNodeType>) {
  const { updateNodeData, deleteElements } = useReactFlow()
  const text = data.text ?? ''
  // 打字期间显示自己这份：写回画布再传回来要隔一拍，直接绑 data.text 会打断中文输入法、光标跳到末尾
  const [draft, setDraft] = useState<string | null>(null)
  return (
    <>
      {selectable && <NodeResizer isVisible={!!selected} minWidth={140} minHeight={72} maxWidth={800} maxHeight={800} color="var(--warning)" />}
      <div
        className="flex size-full flex-col overflow-hidden rounded-lg border"
        style={{
          background: 'color-mix(in oklab, var(--warning) 9%, var(--bg-elev))',
          borderColor: `color-mix(in oklab, var(--warning) ${selected ? 75 : 35}%, var(--border))`,
        }}
      >
        <div className={`note-handle flex h-7 shrink-0 items-center gap-1 pl-2 text-[11px] text-muted-foreground ${selectable ? 'cursor-grab active:cursor-grabbing' : ''}`}>
          <StickyNote className="size-3" />注释
          {selectable && selected && (
            <button
              type="button"
              aria-label="删除注释"
              onClick={() => void deleteElements({ nodes: [{ id }] })}
              className="nodrag ml-auto flex h-7 w-8 items-center justify-center hover:text-destructive focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              <Trash2 className="size-3.5" />
            </button>
          )}
        </div>
        {selectable ? (
          <textarea
            aria-label="注释内容"
            value={draft ?? text}
            maxLength={NOTE_TEXT_MAX}
            placeholder="写点说明，给看这张图的人"
            onChange={(e) => { setDraft(e.target.value); updateNodeData(id, { text: e.target.value }) }}
            onBlur={() => setDraft(null)}
            className={`nodrag nowheel nopan ${BODY} w-full resize-none bg-transparent outline-none placeholder:text-muted-foreground`}
          />
        ) : <div className={`nowheel overflow-auto ${BODY}`}>{text}</div>}
      </div>
    </>
  )
}
