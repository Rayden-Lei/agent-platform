import { useEffect, useState } from 'react'
import { toast } from 'sonner'
import { Loader2 } from 'lucide-react'
import { deleteUser, getUserDeleteImpact, updateUser, type UserDeleteImpact, type UserRow } from '../../api'
import Modal from '../ui/Modal'
import Button from '../ui/Button'
import { errorText } from '../../utils/errors'

// 删除用户前的确认（docs/15 OP-13，删除语义按 D-41 方案 B）：
// 点「删除」先拿服务端的影响预览 —— 有会话 / 运行 / API Key / 定时任务的用户只能停用不能删
// （删掉会级联带走他的运行记录与成本历史）。
// 有阻断项时列清单并给「改为停用」；没有阻断项时才出现真正的删除确认。
interface Props {
  user: UserRow | null
  onClose: () => void
  onChanged: () => void
}

export default function DeleteUserDialog({ user, onClose, onChanged }: Props) {
  const [impact, setImpact] = useState<UserDeleteImpact | null>(null)
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const id = user?.id

  // 换一个用户就清空上一次的预览：否则从 A 切到 B 时会先显示 A 的阻断项
  useEffect(() => {
    setImpact(null)
    setError(null)
    if (!id) return
    setLoading(true)
    getUserDeleteImpact(id)
      .then(setImpact)
      .catch((e) => setError(errorText(e, '加载删除影响失败')))
      .finally(() => setLoading(false))
  }, [id])

  const close = () => {
    setImpact(null)
    setError(null)
    onClose()
  }

  const disable = async () => {
    if (!user) return
    setBusy(true)
    try {
      await updateUser(user.id, { is_active: false })
      toast.success('已停用该账号：不能再登录，历史记录保留')
      onChanged()
      close()
    } catch (e) {
      toast.error(errorText(e, '停用失败'))
    } finally {
      setBusy(false)
    }
  }

  const remove = async () => {
    if (!user) return
    setBusy(true)
    try {
      await deleteUser(user.id)
      toast.success('已删除该用户')
      onChanged()
      close()
    } catch (e) {
      toast.error(errorText(e, '删除失败'))
    } finally {
      setBusy(false)
    }
  }

  const blockers = impact?.blockers ?? []
  const canDelete = impact?.can_delete === true

  return (
    <Modal
      open={!!user}
      size="sm"
      title={user ? `删除用户：${user.username}` : ''}
      onClose={close}
      footer={
        <>
          <Button variant="ghost" size="md" onClick={close}>取消</Button>
          {impact?.is_self ? (
            <Button variant="secondary" size="md" disabled>不能删除当前登录的账号</Button>
          ) : canDelete ? (
            <Button variant="danger" size="md" disabled={busy} onClick={remove}>
              {busy ? '删除中…' : '确认删除'}
            </Button>
          ) : blockers.length > 0 && user?.is_active !== false ? (
            <Button variant="primary" size="md" disabled={busy} onClick={disable}>
              {busy ? '处理中…' : '改为停用'}
            </Button>
          ) : null}
        </>
      }
    >
      {loading && (
        <p className="m-0 flex items-center gap-2 text-[13px] text-muted-foreground">
          <Loader2 className="size-3.5 animate-spin" />正在检查该用户的关联数据…
        </p>
      )}

      {error && <p className="m-0 text-[12.5px] text-destructive">{error}</p>}

      {!loading && !error && impact?.is_self && (
        <p className="m-0 text-[13px] leading-relaxed text-muted-foreground">
          不能删除当前登录的账号。要停用它请先切换到别的管理员账号。
        </p>
      )}

      {!loading && !error && blockers.length > 0 && (
        <div className="flex flex-col gap-3">
          <p className="m-0 text-[13px] leading-relaxed text-foreground">
            该用户仍有关联数据，不能删除；如需禁止其登录请改为停用。
          </p>
          <ul className="m-0 flex flex-col gap-1 rounded-lg border border-border bg-card px-3 py-2.5 text-[13px]">
            {blockers.map((b) => (
              <li key={b.kind} className="flex items-center justify-between gap-3">
                <span>{b.label}</span>
                <span className="tabular-nums text-muted-foreground">{b.count}</span>
              </li>
            ))}
          </ul>
          <p className="m-0 text-[12px] leading-relaxed text-muted-foreground">
            {user?.is_active === false
              ? '该账号已经停用（不能再登录），历史记录与这些关联数据仍然保留。'
              : '删除会连带删掉这些记录（包括运行历史与成本）。若只是不想让他登录，停用即可：历史记录全部保留。'}
          </p>
        </div>
      )}

      {!loading && !error && canDelete && (
        <p className="m-0 text-[13px] leading-relaxed text-foreground">
          删除后不可恢复；审计日志里仍保留该用户名，可追溯这次操作。
        </p>
      )}
    </Modal>
  )
}
