import { LazyLine } from './lazy'
import { axisStyle, useChartTheme } from './theme'

// 折线趋势：单序列（Token、成本随时间的走势）。按状态分布的每日运行数用堆叠柱（StackedBar）：
// 五条线里通常只有"成功"有起伏，其余几条贴着 0 互相压住，柱子反而能同时看出总量与构成。
export interface TrendPoint { date: string; value: number }
interface Props {
  data: TrendPoint[]
  height?: number
  yFormatter?: (v: number) => string
  area?: boolean
}

export default function TrendLine({ data, height, yFormatter, area = false }: Props) {
  const theme = useChartTheme()
  const axis = axisStyle(theme)
  return (
    <LazyLine
      data={data}
      xField="date"
      yField="value"
      height={height}
      autoFit
      style={{ stroke: theme.accent, lineWidth: 2 }}
      // 点少时标出每一天，点多时会糊成一片
      point={data.length <= 20 ? { size: 3, shape: 'circle', style: { lineWidth: 1.5, stroke: theme.surface, fill: theme.accent } } : false}
      area={area ? { style: { fill: theme.accent, fillOpacity: 0.09 } } : undefined}
      axis={{ x: { ...axis.x, labelAutoRotate: false }, y: { ...axis.y, labelFormatter: yFormatter ? (v: number) => yFormatter(v) : undefined } }}
      legend={false}
      animate={false}
    />
  )
}
