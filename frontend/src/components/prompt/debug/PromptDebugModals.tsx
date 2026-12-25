import { useEffect, useState } from 'react'
import { Input } from '@/components/shadcn/input'
import { Label } from '@/components/shadcn/label'
import type { Msg } from '../../chat/types'
import JsonView from '../../common/JsonView'
import Button from '../../ui/Button'
import Modal from '../../ui/Modal'
import { errorText } from '../../../utils/errors'

// 这条回答当时用的提示词：代入变量之后、原样发给模型的那一份。改过几版之后回头看，才知道哪句回答对应哪版提示词
export function SentPromptModal({ msg, onClose }: { msg: Msg | null; onClose: () => void }) {
  const history = msg?.prompt?.history_count ?? 0
  return (
    <Modal open={!!msg} size="lg" title="实际发给模型的提示词" onClose={onClose}
      description={msg ? `${msg.metrics?.model_name ?? ''}${history ? ` · 另带 ${history} 条历史消息` : ' · 没有带历史消息'}` : undefined}>
      <JsonView title="系统提示词" value={msg?.prompt?.system_prompt} maxHeight={520} />
    </Modal>
  )
}

interface SaveProps { open: boolean; version: number; onClose: () => void; onSave: (note: string) => Promise<boolean> }

export function SavePromptModal({ open, version, onClose, onSave }: SaveProps) {
  const [note, setNote] = useState('')
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => { if (open) { setNote(''); setError(null) } }, [open])

  const submit = async () => {
    setSaving(true)
    setError(null)
    try { if (await onSave(note)) onClose() } catch (e) { setError(errorText(e, '保存失败')) } finally { setSaving(false) }
  }
  return (
    <Modal
      open={open}
      size="sm"
      title="保存为新版本"
      description={`在 v${version} 的基础上生成新版本，旧版本随时能回滚`}
      onClose={onClose}
      footer={<><Button variant="ghost" size="md" onClick={onClose}>取消</Button><Button variant="primary" size="md" disabled={saving} onClick={submit}>{saving ? '保存中…' : '保存'}</Button></>}
    >
      <div className="flex flex-col gap-1.5">
        <Label htmlFor="debug-change-note">变更说明（可选）</Label>
        <Input id="debug-change-note" value={note} maxLength={500} onChange={(e) => setNote(e.target.value)} placeholder="为什么改？例如：补充退款政策" />
        <p className="m-0 text-[12px] text-muted-foreground">只保存提示词与变量声明；这里填的变量取值和模型参数不会存。</p>
        {error && <p className="m-0 text-[12.5px] text-destructive">{error}</p>}
      </div>
    </Modal>
  )
}
