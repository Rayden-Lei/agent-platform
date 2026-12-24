import type { AgentConfigValues } from './ConfigSections'
import { OptionalNumberField, Section, SwitchField } from './SectionParts'

// 装配页「对话设置」（docs/15 AG-08、CH-13、CH-16）：带几条历史、一轮最多调几次工具、能不能上传文件、要不要追问建议。
// 取值范围与后端 schemas.ChatConfig 一致；数字留空 = 跟随全局
export const HISTORY_MAX = 50
export const TOOL_ROUNDS_MAX = 10

interface Props {
  values: AgentConfigValues
  errors: Partial<Record<keyof AgentConfigValues, string>>
  onChange: (patch: Partial<AgentConfigValues>) => void
}

export default function ChatSettingsSection({ values, errors, onChange }: Props) {
  return (
    <Section id="chat" title="对话设置">
      <OptionalNumberField
        id="agent-history"
        label="带几条历史消息"
        hint={`每次提问时一起发给模型的最近消息数，0～${HISTORY_MAX}。越多越记得前文，也越慢越贵；填 0 则每个问题单独回答。`}
        error={errors.history_messages}
        value={values.history_messages}
        min={0}
        max={HISTORY_MAX}
        onChange={(history_messages) => onChange({ history_messages })}
      />
      <OptionalNumberField
        id="agent-tool-rounds"
        label="一次回答最多调几轮工具"
        hint={`1～${TOOL_ROUNDS_MAX}。超过就停止并提示，防止模型反复调用停不下来。`}
        error={errors.max_tool_iterations}
        value={values.max_tool_iterations}
        min={1}
        max={TOOL_ROUNDS_MAX}
        onChange={(max_tool_iterations) => onChange({ max_tool_iterations })}
      />
      <SwitchField
        id="agent-attachments"
        label="允许上传文件"
        hint="在对话里上传文档、表格后就着内容提问。只对登录用户开放，API Key 与分享链接的访客不能上传。"
        checked={values.allow_attachments}
        onChange={(allow_attachments) => onChange({ allow_attachments })}
      />
      <SwitchField
        id="agent-suggestions"
        label="回答后给出追问建议"
        hint="答完后给最多 3 个可以接着问的问题，点一下就发送。每轮多一次模型调用，费用计入这个智能体；分享链接的访客看不到。"
        checked={values.suggested_questions}
        onChange={(suggested_questions) => onChange({ suggested_questions })}
      />
    </Section>
  )
}
