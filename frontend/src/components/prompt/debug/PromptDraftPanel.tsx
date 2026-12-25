import type { ModelParams, PromptVariable } from '../../../api'
import { usedVariables } from '../../../utils/promptVariables'
import ModelParamsFields from '../../models/ModelParamsFields'
import Panel from '../../ui/Panel'
import VariableInputs from '../VariableInputs'

// 调试台左栏：提示词、变量取值、模型参数。三样都是"下一次提问就生效"，不用保存；取值与参数只在这页用，不会存进模板
interface Props {
  content: string
  onContentChange: (content: string) => void
  variables: PromptVariable[]
  values: Record<string, string>
  onValuesChange: (values: Record<string, string>) => void
  params: ModelParams
  onParamsChange: (params: ModelParams) => void
}

export default function PromptDraftPanel({ content, onContentChange, variables, values, onValuesChange, params, onParamsChange }: Props) {
  const used = new Set(usedVariables(content))
  // 声明了但没用到的不必填，只提一句；必填的例外 —— 不管用没用到，后端都要求有值
  const shown = variables.filter((v) => used.has(v.name) || v.required)
  const unused = variables.filter((v) => !used.has(v.name)).map((v) => v.name)
  return (
    <div className="flex flex-col gap-3">
      <Panel title="系统提示词">
        <textarea
          aria-label="系统提示词"
          rows={14}
          value={content}
          onChange={(e) => onContentChange(e.target.value)}
          placeholder={'你是{{role}}，请用{{tone}}的语气回答。'}
          className="block w-full resize-y rounded-lg border border-input bg-transparent px-3 py-2 font-mono text-[13px] leading-relaxed outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50"
        />
        <p className="m-0 mt-2 text-[12px] leading-relaxed text-muted-foreground">写上 {'{{名字}}'} 就多一个变量，下面会出现它的输入框，保存时自动声明。</p>
      </Panel>
      <Panel title="变量取值" bodyClassName="flex flex-col gap-3">
        {shown.length ? <VariableInputs variables={shown} values={values} onChange={onValuesChange} idPrefix="debug-var" />
          : <span className="text-[13px] text-muted-foreground">提示词里没有变量，按原文发给模型</span>}
        {unused.length > 0 && <span className="text-[12px] text-muted-foreground">声明了但提示词里没用到：{unused.join('、')}</span>}
      </Panel>
      <Panel title="模型参数" subtitle="留空用各模型自己的默认值">
        <ModelParamsFields value={params} onChange={onParamsChange} inherited={{}} />
      </Panel>
    </div>
  )
}
