// 把常见的 5 段 cron 翻成一句人话（"工作日 09:00"）。只翻有把握的写法，其余返回 null、页面照常显示原表达式：
// 翻错比不翻更糟。星期按标准 cron（0 和 7 是周日），与后端 core/scheduler.build_cron_trigger 一致。
const WEEKDAY = ['日', '一', '二', '三', '四', '五', '六', '日']

const isNumber = (s: string) => /^\d{1,2}$/.test(s)
const step = (s: string) => /^\*\/(\d{1,2})$/.exec(s)?.[1]

export function describeCron(expr: string): string | null {
  const parts = expr.trim().split(/\s+/)
  if (parts.length !== 5) return null
  const [minute, hour, day, month, weekday] = parts
  if (month !== '*') return null
  if (day === '*' && weekday === '*') {
    if (minute === '*' && hour === '*') return '每分钟'
    if (step(minute) && hour === '*') return `每 ${step(minute)} 分钟`
    if (isNumber(minute) && hour === '*') return `每小时的第 ${Number(minute)} 分`
    if (isNumber(minute) && step(hour)) return `每 ${step(hour)} 小时`
  }
  if (!isNumber(minute) || !isNumber(hour)) return null
  const time = `${hour.padStart(2, '0')}:${minute.padStart(2, '0')}`
  if (day === '*' && weekday === '*') return `每天 ${time}`
  if (day === '*' && weekday === '1-5') return `工作日 ${time}`
  if (day === '*' && /^[0-7](,[0-7])*$/.test(weekday)) return `每周${weekday.split(',').map((d) => WEEKDAY[Number(d)]).join('、')} ${time}`
  if (isNumber(day) && weekday === '*') return `每月 ${Number(day)} 日 ${time}`
  return null
}
