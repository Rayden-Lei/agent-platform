import { LazyPie } from './lazy'
import { useChartTheme } from './theme'

// 环图：占比分布（文档状态）；statusColors 时按状态语义色。
export interface DonutSlice { type: string; value: number; key?: string }
interface Props {
  data: DonutSlice[]
  height?: number
  statusColors?: boolean
}

export default function Donut({ data, height, statusColors = false }: Props) {
  const theme = useChartTheme()
  const range = statusColors ? data.map((d) => theme.status[d.key ?? ''] ?? theme.palette[0]) : theme.palette
  return (
    <LazyPie
      data={data}
      angleField="value"
      colorField="type"
      innerRadius={0.62}
      height={height}
      autoFit
      scale={{ color: { range } }}
      label={{ text: 'value', position: 'outside', fontSize: 11, fill: theme.label, connectorStroke: theme.grid, connectorLineWidth: 1 }}
      legend={{ color: { position: 'right', itemLabelFontSize: 12, itemLabelFill: theme.label } }}
      style={{ lineWidth: 2, stroke: theme.surface }}
      animate={false}
    />
  )
}
