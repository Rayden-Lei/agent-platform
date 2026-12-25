import type { ReactNode } from 'react'
import Segmented from '../../components/ui/Segmented'

// 编辑器右侧面板：「配置」改选中的节点或连线，「调试」试运行当前画布。页签钉住，只有内容区滚动。
// 桌面端是右栏，手机上放进底部抽屉（EditorSheets），两边用同一份。
export type PanelTab = 'config' | 'debug'

interface Props {
  tab: PanelTab
  onTabChange: (tab: PanelTab) => void
  running: boolean // 切去改配置时，也看得出试运行还没跑完
  config: ReactNode
  debug: ReactNode
}

const BODY = 'min-h-0 flex-1 overflow-auto p-4'

export default function SidePanel({ tab, onTabChange, running, config, debug }: Props) {
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="shrink-0 border-b border-border px-4 py-2.5">
        <Segmented
          aria-label="右侧面板"
          value={tab}
          onChange={onTabChange}
          options={[
            { value: 'config', label: '配置' },
            { value: 'debug', label: running ? <span className="inline-flex items-center gap-1.5">调试<span role="img" aria-label="试运行进行中" className="size-1.5 rounded-full motion-safe:animate-pulse" style={{ background: 'var(--info)' }} /></span> : '调试' },
          ]}
        />
      </div>
      {tab === 'config' && <div className={BODY}>{config}</div>}
      {/* 藏起来不卸载：调试时要来回切去改提示词、改代码，填好的单节点输入与滚动位置不能丢 */}
      <div className={tab === 'debug' ? BODY : 'hidden'}>{debug}</div>
    </div>
  )
}
