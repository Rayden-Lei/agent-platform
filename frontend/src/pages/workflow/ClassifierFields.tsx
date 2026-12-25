import type { ModelRow } from '../../api'
import type { OptionSource } from '../../hooks/useOptionSearch'
import { newQuestionClass, type QuestionClass } from './edgeBranches'
import { Choices, DeclarationList, Field, TextArea } from './formControls'
import type { NodeFormValues } from './NodeConfigForm'
import RefInput, { type RefContext } from './RefInput'

// 问题分类节点的配置（docs/15 WF-15）：用哪个模型、分哪几类。每个类别在画布上就是一个出口，另外固定带一个「其他」。
const CLASSES_MAX = 10 // 与后端 classifier.CLASSES_MAX 一致

interface Props {
  values: NodeFormValues
  onChange: (patch: Partial<NodeFormValues>) => void
  models: OptionSource<ModelRow>
  refs: RefContext
}

export default function ClassifierFields({ values, onChange, models, refs }: Props) {
  const chosen = models.find(values.model_id)
  // 已停用的不给选；原来选的模型后来被停用了，要让人看出来是它的问题
  const chosenLabel = chosen && (chosen.is_enabled ? chosen.name : `${chosen.name}（已停用）`)
  return (
    <>
      <Field label="用哪个模型判断">
        <Choices
          value={values.model_id}
          options={models.items.filter((m) => m.is_enabled).map((m) => ({ value: m.id, label: m.name }))}
          search={models}
          selectedLabel={chosenLabel}
          placeholder="选择模型"
          onChange={(v) => onChange({ model_id: v })}
        />
      </Field>
      <DeclarationList
        label="类别"
        hint="2～10 个，每个类别在节点上有自己的出口。说明写清哪些话算这一类，分得更准；都不符合时走「其他」。"
        rows={values.classes}
        max={CLASSES_MAX}
        fields={[{ key: 'name', placeholder: '类别名称，如 退款' }, { key: 'description', placeholder: '说明（可空），如 要退钱、要退货' }]}
        onChange={(rows: QuestionClass[]) => onChange({ classes: rows.map((r) => (r.id ? r : { ...r, ...newQuestionClass() })) })}
      />
      <Field label="补充说明(可选)">
        <TextArea value={values.instruction} onChange={(v) => onChange({ instruction: v })} placeholder="容易混淆时怎么分，如：催退款算退款，不算投诉" />
      </Field>
      <Field label="对什么分类(可选)">
        <RefInput value={values.input_ref} onChange={(v) => onChange({ input_ref: v })} placeholder="留空 = 上一个节点的输出" refs={refs} ariaLabel="对什么分类" />
      </Field>
    </>
  )
}
