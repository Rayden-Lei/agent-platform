// 模型能力标签与系统默认用途的中文文案（docs/15 RS-02）。
// value 与后端 models.capabilities 的白名单一一对应，界面只从这里取 label，不在页面里散写中文。
export type ModelCapability = 'vision' | 'tools' | 'reasoning'

export interface CapabilityOption {
  value: ModelCapability
  label: string
  hint: string
}

export const MODEL_CAPABILITIES: CapabilityOption[] = [
  { value: 'vision', label: '图片理解', hint: '能读图片内容，供带图对话使用' },
  { value: 'tools', label: '工具调用', hint: '支持 function calling / 技能调用' },
  { value: 'reasoning', label: '深度思考', hint: '支持思考过程（reasoning content）' },
]

export const CAPABILITY_LABELS: Record<string, string> = Object.fromEntries(
  MODEL_CAPABILITIES.map((c) => [c.value, c.label]),
)

export const capabilityLabel = (value: string): string => CAPABILITY_LABELS[value] ?? value

// 系统默认用途：key 与 GET/PUT /models/defaults 的响应字段一一对应
export type DefaultModelRole = 'default_chat_model' | 'system_task_model'

export interface DefaultModelRoleMeta {
  key: DefaultModelRole
  label: string
  hint: string
}

export const DEFAULT_MODEL_ROLES: DefaultModelRoleMeta[] = [
  {
    key: 'default_chat_model',
    label: '默认对话模型',
    hint: '新建智能体时预选它；只是预选，可在创建时改掉。',
  },
  {
    key: 'system_task_model',
    label: '系统任务模型',
    hint: '对话的历史摘要与检索改写用它；未配置或不可用时退回智能体自己的模型。',
  },
]

export const DEFAULT_MODEL_ROLE_LABELS: Record<DefaultModelRole, string> = {
  default_chat_model: '默认对话模型',
  system_task_model: '系统任务模型',
}
