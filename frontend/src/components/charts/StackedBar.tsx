import { LazyColumn } from './lazy'
import { axisStyle, statusSeriesColor, useChartTheme } from './theme'

// 柱状图：有 series 时堆叠（按状态的每日运行数），没有时单色；horizontal 是条形图（Top N、节点耗时）。
export interface BarPoint { x: string; value: number; series?: string }
interface Props {
  data: BarPoint[]
  height?: number
  horizontal?: boolean
  yFormatter?: (v: number) => string
  statusSeries?: boolean
  /** 多序列默认带图例；页面自己画了图例（带合计）时关掉 */
  legend?: boolean
}

export default function StackedBar({ data, height, horizontal = false, yFormatter, statusSeries = false, legend = true }: Props) {
  const theme = useChartTheme()
  const axis = axisStyle(theme)
  const multi = data.some((d) => d.series !== undefined)
  const seriesNames = Array.from(new Set(data.map((d) => d.series).filter(Boolean))) as string[]
  const range = statusSeries ? seriesNames.map((s, i) => statusSeriesColor(theme, s, theme.palette[i % theme.palette.length])) : theme.palette
  // 单序列圆柱顶（条形图转置后就是右端）；堆叠的中间段圆角会露缝，保持直角
  const radius = multi ? {} : { radiusTopLeft: 3, radiusTopRight: 3 }
  return (
    <LazyColumn
      data={data}
      xField="x"
      yField="value"
      colorField={multi ? 'series' : undefined}
      stack={multi}
      height={height}
      autoFit
      coordinate={horizontal ? { transform: [{ type: 'transpose' }] } : undefined}
      scale={multi ? { color: { range } } : undefined}
      axis={{ x: axis.x, y: { ...axis.y, labelFormatter: yFormatter ? (v: number) => yFormatter(v) : undefined } }}
      legend={multi && legend ? { color: { position: 'top', itemLabelFill: theme.label } } : false}
      style={{ ...radius, maxWidth: 28, ...(multi ? {} : { fill: theme.accent }) }}
      animate={false}
    />
  )
}
