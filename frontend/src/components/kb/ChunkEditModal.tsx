import { useEffect, useState } from 'react'
import { Textarea } from '@/components/shadcn/textarea'
import Modal from '../ui/Modal'
import Button from '../ui/Button'
import type { ChunkRow } from '../../api'

// 新增 / 编辑切片共用一个弹窗：多行正文、字数统计、超限禁用提交（服务端同样校验，1～8000 字）。
// 本地状态按切片 id 重建：列表刷新（新对象、同 id）不会把正在编辑的文本冲掉，换一条或重新打开才重灌。
const MAX = 8000

interface Props {
  open: boolean
  chunk: ChunkRow | null
  saving: boolean
  onClose: () => void
  /** 返回 true 表示已保存成功，弹窗自行关闭 */
  onSubmit: (content: string) => Promise<boolean>
}

export default function ChunkEditModal({ open, chunk, saving, onClose, onSubmit }: Props) {
  const [text, setText] = useState('')
  useEffect(() => {
    if (open) setText(chunk?.content ?? '')
    // 只按"哪条切片"重灌：列表刷新带来的同 id 新对象不重置编辑中的文本
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, chunk?.id])

  const content = text.trim()
  const length = content.length
  const tooLong = length > MAX
  const unchanged = !!chunk && content === chunk.content.trim()
  const invalid = length === 0 || tooLong || unchanged

  const submit = async () => {
    if (invalid || saving) return
    const ok = await onSubmit(content)
    if (ok) onClose()
  }

  return (
    <Modal
      open={open}
      size="lg"
      title={chunk ? '编辑切片' : '新增切片'}
      description={chunk
        ? '改正文会重新计算这条切片的向量；只改启停请用列表里的开关'
        : '人工新增的切片在重新解析或替换文件时保留（来源标为「人工」）'}
      onClose={onClose}
      bodyClassName="flex flex-col gap-2"
      footer={
        <>
          <span className={tooLong ? 'mr-auto text-[12.5px] text-destructive' : 'mr-auto text-[12.5px] text-muted-foreground'}>
            {length.toLocaleString()} / {MAX.toLocaleString()} 字
          </span>
          <Button variant="ghost" size="md" disabled={saving} onClick={onClose}>取消</Button>
          <Button variant="primary" size="md" disabled={invalid || saving} onClick={submit}>{saving ? '保存中…' : '保存'}</Button>
        </>
      }
    >
      <Textarea
        value={text}
        onChange={(e) => setText(e.target.value)}
        rows={16}
        className="min-h-[300px] text-[13px] leading-relaxed"
        placeholder="切片正文（去首尾空白后 1～8000 字）"
        aria-label="切片正文"
      />
      {tooLong && <p className="m-0 text-[12.5px] text-destructive">超过 {MAX.toLocaleString()} 字，请拆成多条再提交</p>}
      {!tooLong && length === 0 && <p className="m-0 text-[12.5px] text-muted-foreground">正文不能为空</p>}
      {unchanged && !tooLong && <p className="m-0 text-[12.5px] text-muted-foreground">正文没有改动</p>}
    </Modal>
  )
}
