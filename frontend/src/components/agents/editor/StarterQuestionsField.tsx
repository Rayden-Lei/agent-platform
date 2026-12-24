import { useRef } from 'react'
import { Plus, Trash2 } from 'lucide-react'
import { Input } from '@/components/shadcn/input'
import Button from '../../ui/Button'

// 开场问题编辑（docs/15 AG-06）：一行一条，访客与调用者在新会话首屏点一下就发出去。上限与后端 schemas.ChatConfig 一致。
export const STARTER_QUESTIONS_MAX = 6
export const STARTER_QUESTION_MAX_CHARS = 100

/** 去掉首尾空白、空行与重复项：保存、调试预览、"有没有改动"都按这个口径，编辑时留着的空行不算改动 */
export const cleanQuestions = (questions: string[]) => Array.from(new Set(questions.map((q) => q.trim()).filter(Boolean)))

interface Props {
  value: string[]
  onChange: (next: string[]) => void
  onBlur: () => void
}

export default function StarterQuestionsField({ value, onChange, onBlur }: Props) {
  const added = useRef(false) // 点"添加问题"出来的新行直接可以打字；打开页面时已有的行不抢焦点
  return (
    <div className="flex flex-col gap-2">
      {value.map((question, i) => (
        // key 用序号：内容就是正在编辑的值，拿它当 key 每敲一个字都会换掉输入框、丢焦点
        <div key={i} className="flex items-center gap-1.5">
          <Input
            value={question}
            autoFocus={added.current && i === value.length - 1}
            placeholder="例如：你能帮我做什么？"
            aria-label={`开场问题 ${i + 1}`}
            aria-invalid={question.trim().length > STARTER_QUESTION_MAX_CHARS}
            onChange={(e) => onChange(value.map((q, j) => (j === i ? e.target.value : q)))}
            onBlur={onBlur}
          />
          <Button size="md" variant="ghost" aria-label={`删除开场问题 ${i + 1}`} onClick={() => onChange(value.filter((_, j) => j !== i))}>
            <Trash2 className="size-3.5" />
          </Button>
        </div>
      ))}
      <div>
        <Button size="md" variant="secondary" icon={<Plus />} disabled={value.length >= STARTER_QUESTIONS_MAX} onClick={() => { added.current = true; onChange([...value, '']) }}>
          添加问题
        </Button>
      </div>
    </div>
  )
}
