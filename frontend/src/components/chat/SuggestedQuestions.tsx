import { CornerDownRight } from 'lucide-react'

// 最后一条回答下面的追问建议（docs/15 CH-16）：点一下直接发送。
// 比开场问题（ChatWelcome 的整行卡片）更轻：它跟在正文后面，抢了回答的注意力就本末倒置了
interface Props {
  questions: string[]
  onPick: (question: string) => void
}

export default function SuggestedQuestions({ questions, onPick }: Props) {
  return (
    <div role="group" aria-label="接着可以问" className="mt-3 flex animate-in flex-col items-start gap-1.5 duration-200 fade-in motion-reduce:animate-none">
      {questions.map((q) => (
        <button
          key={q}
          type="button"
          onClick={() => onPick(q)}
          className="inline-flex max-w-full items-start gap-2 rounded-lg border border-border bg-card px-3 py-1.5 text-left text-[13px] leading-relaxed text-muted-foreground outline-none transition-colors hover:border-primary/45 hover:text-foreground focus-visible:ring-[3px] focus-visible:ring-ring/50 [@media(pointer:coarse)]:min-h-11 [@media(pointer:coarse)]:items-center"
        >
          <CornerDownRight className="mt-[3px] size-3.5 shrink-0 text-primary [@media(pointer:coarse)]:mt-0" aria-hidden="true" />
          {/* 换行不截断：点了就发出去，发送前得看得到完整的问题 */}
          <span className="min-w-0 break-words">{q}</span>
        </button>
      ))}
    </div>
  )
}
