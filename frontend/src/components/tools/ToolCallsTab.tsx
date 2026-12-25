import { useState } from 'react'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/shadcn/select'
import { statusOptions } from '../../constants/status'
import ToolCallList from './ToolCallList'
import ToolUsage from './ToolUsage'

// 工具抽屉的「调用记录」页签（docs/15 RS-09）：上面是近期用量，下面是逐条记录，可按结果筛
export default function ToolCallsTab({ toolId }: { toolId: number }) {
  const [status, setStatus] = useState<string | undefined>()
  return (
    <div className="flex flex-col gap-4">
      <ToolUsage toolId={toolId} />
      <section className="flex flex-col gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="m-0 text-[13px] font-semibold text-foreground">逐条记录</h3>
          <span className="text-[12px] text-muted-foreground">含工具页测试与调试</span>
          <Select value={status ?? 'all'} onValueChange={(v) => setStatus(v === 'all' ? undefined : v)}>
            <SelectTrigger size="sm" className="ml-auto h-8 w-[110px] text-[13px]" aria-label="调用结果"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="all">全部结果</SelectItem>
              {statusOptions('toolCall').map((o) => <SelectItem key={o.value} value={o.value}>{o.label}</SelectItem>)}
            </SelectContent>
          </Select>
        </div>
        <ToolCallList by="tool" filters={{ tool_id: toolId, status }} empty={status ? '没有这种结果的调用' : '还没有被调用过。点右上角「测试」试一次，记录会出现在这里'} />
      </section>
    </div>
  )
}
