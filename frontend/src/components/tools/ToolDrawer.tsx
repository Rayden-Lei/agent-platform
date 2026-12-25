import { FlaskConical } from 'lucide-react'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/shadcn/tabs'
import type { ToolRow } from '../../api'
import Drawer from '../ui/Drawer'
import Button from '../ui/Button'
import ToolCallsTab from './ToolCallsTab'
import ToolInfo from './ToolInfo'

// 工具抽屉：「详情」看怎么配的，「调用记录」看最近好不好用；测试 / 编辑在头部。
// 从列表的"近 7 天"点进来直接停在调用记录
export type ToolTab = 'detail' | 'calls'
interface Props {
  tool: ToolRow | null
  initialTab: ToolTab
  /** 每测试一次加一：调用记录据此重新加载，刚测的那次马上看得到 */
  testCount: number
  canManage: boolean
  onClose: () => void
  onTest: (tool: ToolRow) => void
  onEdit: (tool: ToolRow) => void
}

export default function ToolDrawer({ tool, initialTab, testCount, canManage, onClose, onTest, onEdit }: Props) {
  return (
    <Drawer
      open={!!tool}
      title={tool ? `工具：${tool.name}` : ''}
      onClose={onClose}
      width={720}
      extra={tool && (
        <>
          <Button icon={<FlaskConical className="size-3.5" />} onClick={() => onTest(tool)}>测试</Button>
          <Button variant="primary" disabled={!canManage} onClick={() => onEdit(tool)}>编辑</Button>
        </>
      )}
    >
      {tool && (
        <Tabs key={tool.id} defaultValue={initialTab} className="gap-3">
          <TabsList variant="line" className="w-full justify-start">
            <TabsTrigger value="detail" className="flex-none px-2.5">详情</TabsTrigger>
            <TabsTrigger value="calls" className="flex-none px-2.5">调用记录</TabsTrigger>
          </TabsList>
          <TabsContent value="detail"><ToolInfo tool={tool} /></TabsContent>
          {/* Radix 只挂载当前页签：切到「调用记录」才发起请求 */}
          <TabsContent value="calls"><ToolCallsTab key={testCount} toolId={tool.id} /></TabsContent>
        </Tabs>
      )}
    </Drawer>
  )
}
