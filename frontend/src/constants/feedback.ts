// 助手回答反馈的原因字典（docs/15 CH-09）：value 与后端 feedback_service 的白名单一一对应，
// like 与 dislike 各自一组，混用会被服务端 422。label 只用于界面展示。
export type FeedbackRating = 'like' | 'dislike'

export interface FeedbackReason {
  value: string
  label: string
}

export const FEEDBACK_REASONS: Record<FeedbackRating, FeedbackReason[]> = {
  like: [
    { value: 'accurate', label: '回答准确' },
    { value: 'helpful', label: '解决了问题' },
    { value: 'well_formatted', label: '排版清晰' },
  ],
  dislike: [
    { value: 'inaccurate', label: '回答不准确' },
    { value: 'irrelevant', label: '答非所问' },
    { value: 'incomplete', label: '回答不完整' },
    { value: 'citation_wrong', label: '引用有误' },
    { value: 'format', label: '排版 / 格式问题' },
    { value: 'unsafe', label: '不安全或不当内容' },
    { value: 'other', label: '其他' },
  ],
}

export const FEEDBACK_REASON_LABELS: Record<string, string> = Object.fromEntries(
  [...FEEDBACK_REASONS.like, ...FEEDBACK_REASONS.dislike].map((r) => [r.value, r.label]),
)
