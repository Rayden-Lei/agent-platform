import { useEffect, useRef, useState } from 'react'
import { Input } from '@/components/shadcn/input'
import { Label } from '@/components/shadcn/label'
import { previewScheduleCron, type CronPreview } from '../../api'
import { errorText } from '../../utils/errors'
import { dayjs } from '../../utils/time'

// 定时任务的 cron 输入：常用示例 + 输入停止后预览接下来几次触发时间（POST /schedules/preview）。
// 从 ScheduleForm 拆出：预览的防抖、竞态、三种失败提示自成一块，表单只管字段与提交。
interface Props { id: string; value: string; onChange: (value: string) => void; active: boolean }

const CRON_EXAMPLES = [['*/5 * * * *', '每 5 分钟'], ['0 * * * *', '每小时整点'], ['0 9 * * 1-5', '工作日 9:00'], ['30 2 1 * *', '每月 1 日 2:30']]
// 输入停止多久后请求预览：太短会把每个按键都变成一次请求，太长则反馈迟钝
const PREVIEW_DEBOUNCE_MS = 400
// 与后端 CronPreviewIn / ScheduleIn 的 cron 长度上限一致：超出时后端回 422 英文校验文案，输入框先挡住
const CRON_MAX_LENGTH = 100

export default function CronField({ id, value, onChange, active }: Props) {
  // 预览结果带上它对应的表达式：输入改了但新结果还没回来时，不把上一条表达式的时间当成当前的显示
  const [preview, setPreview] = useState<{ cron: string; result: CronPreview } | null>(null)
  // 服务端解释 cron 用的时区：拿到一次就记住，换表达式不影响它
  const [timezone, setTimezone] = useState<string | null>(null)
  // 预览请求本身失败（网络 / 登录过期）：如实显示，不假装"表达式没问题"也不静默吞掉
  const [previewError, setPreviewError] = useState<string | null>(null)
  // 竞态处理：只认最后一次请求的结果，先发的请求后到时丢弃
  const previewSeq = useRef(0)
  const cron = value.trim()

  useEffect(() => {
    const seq = ++previewSeq.current
    setPreviewError(null)
    if (!active || !cron) { setPreview(null); return }
    const timer = setTimeout(() => {
      previewScheduleCron(cron)
        .then((res) => {
          if (previewSeq.current !== seq) return
          setPreview({ cron, result: res })
          setTimezone(res.timezone)
        })
        // 预览失败不拦保存：保存时后端仍会校验并给出 422 文案
        .catch((e) => {
          if (previewSeq.current !== seq) return
          setPreview(null)
          setPreviewError(errorText(e, '预览失败'))
        })
    }, PREVIEW_DEBOUNCE_MS)
    return () => clearTimeout(timer)
  }, [active, cron])

  const current = preview?.cron === cron ? preview.result : null
  // 预览时间按**浏览器本地时区**展示：用户看的是自己墙上的时间；与服务端解释 cron 的时区不同时额外说明
  const browserTimezone = Intl.DateTimeFormat().resolvedOptions().timeZone

  return (
    <div className="flex flex-col gap-1.5">
      <Label htmlFor={id}>
        Cron 表达式（分 时 日 月 周，按{timezone ? ` ${timezone} ` : '服务器配置的'}时区；周：0 或 7 = 周日，1 = 周一）
      </Label>
      <Input id={id} value={value} maxLength={CRON_MAX_LENGTH} placeholder="*/5 * * * *" className="font-mono" onChange={(e) => onChange(e.target.value)} />
      <div className="flex flex-wrap gap-x-3 gap-y-1">
        {CRON_EXAMPLES.map(([expr, label]) => (
          <button key={expr} type="button" className="text-[12px] text-primary hover:underline" onClick={() => onChange(expr)}>
            {label} <code className="font-mono">{expr}</code>
          </button>
        ))}
      </div>
      {previewError && <p className="m-0 text-[12px] text-destructive">{previewError}</p>}
      {cron && !previewError && !current && <p className="m-0 text-[12px] text-muted-foreground">正在计算接下来的触发时间…</p>}
      {current && !current.valid && <p className="m-0 text-[12px] text-destructive">{current.error}</p>}
      {/* 语法合法但永远不触发（如 2 月 30 日）：必须说出来，否则用户以为"没报错 = 会跑" */}
      {current?.valid && current.next_runs.length === 0 && (
        <p className="m-0 text-[12px] text-destructive">表达式合法，但未来不会触发，请检查日 / 月组合</p>
      )}
      {current?.valid && current.next_runs.length > 0 && (
        <div className="m-0 text-[12px] text-muted-foreground">
          <span>接下来 {current.next_runs.length} 次：</span>
          {current.next_runs.map((iso) => (
            <span key={iso} className="mr-2 inline-block font-mono">{dayjs(iso).format('MM-DD ddd HH:mm')}</span>
          ))}
          {current.timezone !== browserTimezone && <p className="m-0">以上按你的浏览器时区显示（{browserTimezone}）</p>}
        </div>
      )}
    </div>
  )
}
