import { Suspense } from 'react'
import { LazyTinyLine } from './lazy'
import { useChartTheme } from './theme'

// 迷你折线：近期走势，无坐标轴。
interface Props {
  data: number[]
  height?: number
}

export default function Sparkline({ data, height = 36 }: Props) {
  const theme = useChartTheme()
  if (!data.length) return null
  return (
    <Suspense fallback={<div style={{ height }} />}>
      {/* @ant-design/plots 2.x 的 Tiny.Line 不再接受纯数字数组，要写明 x / y 字段，否则抛 "Missing encode for x or y channel"、图是空的 */}
      <LazyTinyLine data={data.map((value, index) => ({ index, value }))} xField="index" yField="value" height={height} autoFit
        style={{ stroke: theme.accent, lineWidth: 1.5 }} animate={false} />
    </Suspense>
  )
}
