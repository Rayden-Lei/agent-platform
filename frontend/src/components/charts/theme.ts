import { useMemo } from 'react'
import { useTheme } from '../../store/theme'

// 图表主题：颜色从当前主题的 CSS 变量取，切换配色 / 深色时图表跟着变（docs/07 第 6 节）。
// 图表画在 canvas 上，不认 var(--x)，所以要先读成具体色值；此前写死一套浅色的灰网格与白描边，深色主题下刺眼。

export interface ChartTheme {
  accent: string
  /** 分类色：没有语义的多序列用 */
  palette: string[]
  /** 运行状态 → 颜色，与 StatusTag 同语义 */
  status: Record<string, string>
  label: string
  grid: string
  surface: string
}

const readVars = () => {
  const style = getComputedStyle(document.documentElement)
  return (name: string) => style.getPropertyValue(name).trim()
}

export function useChartTheme(): ChartTheme {
  const theme = useTheme((s) => s.theme)
  return useMemo(() => {
    const v = readVars()
    return {
      accent: v('--accent'),
      palette: [v('--accent'), '#0d9488', '#d97706', '#64748b', '#9a3412', '#0ea5e9'],
      status: {
        success: v('--success'), failed: v('--danger'), cancelled: v('--border-strong'), awaiting_review: v('--warning'), running: v('--info'),
        ready: v('--success'),
      },
      label: v('--fg-subtle'),
      grid: v('--border'),
      surface: v('--bg-elev'),
    }
    // theme 不直接用到，但它一变 <html data-theme> 就变了，上面读到的值要重算
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [theme])
}

export const RUN_STATUS_SERIES = ['success', 'failed', 'cancelled', 'awaiting_review', 'running'] as const
export const STATUS_SERIES_LABEL: Record<string, string> = { success: '成功', failed: '失败', cancelled: '已取消', awaiting_review: '待审核', running: '运行中' }

// 序列名既可能是状态码也可能是中文标签（图例、悬浮提示要显示中文），两种都能查到颜色
export const statusSeriesColor = (theme: ChartTheme, series: string, fallback: string) =>
  theme.status[series] ?? theme.status[Object.keys(STATUS_SERIES_LABEL).find((k) => STATUS_SERIES_LABEL[k] === series) ?? ''] ?? fallback

export const CHART_HEIGHT = 260

/** 坐标轴：只保留横向浅网格，去掉轴线与刻度线。labelOpacity 必须写：G2 默认 0.45，叠在次要色上几乎看不清 */
export const axisStyle = (t: ChartTheme) => ({
  x: { labelAutoHide: true, title: false, line: false, tick: false, labelFontSize: 11, labelFill: t.label, labelOpacity: 1, grid: null },
  y: { title: false, line: false, tick: false, labelFontSize: 11, labelFill: t.label, labelOpacity: 1, grid: true, gridStroke: t.grid, gridStrokeOpacity: 1, gridLineWidth: 1, gridLineDash: [0, 0] },
})
