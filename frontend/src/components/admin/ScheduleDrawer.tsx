import { Play } from 'lucide-react'
import { Link } from 'react-router-dom'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/shadcn/tabs'
import type { ScheduleRow } from '../../api'
import JsonView from '../common/JsonView'
import ResourceLink from '../common/ResourceLink'
import StatusTag from '../common/StatusTag'
import TimeCell from '../common/TimeCell'
import RunsTable from '../runs/RunsTable'
import Drawer from '../ui/Drawer'
import Button from '../ui/Button'
import { InfoItem, InfoList } from '../ui/InfoList'
import { CronCell, NextRunCell } from './scheduleColumns'
import ScheduleFiresTab from './ScheduleFiresTab'

// 定时任务详情抽屉：计划与状态、固定输入、该工作流的定时触发运行记录；立即运行 / 编辑在头部。
// 触发记录（docs/15 OP-12）单独一个页签：成功 / 失败 / 跳过 / 错过都留痕，只在切到该页签时才请求。
interface Props { schedule: ScheduleRow | null; schedulerRunning: boolean; onClose: () => void; onRunNow: (s: ScheduleRow) => void; onEdit: (s: ScheduleRow) => void }

export default function ScheduleDrawer({ schedule: s, schedulerRunning, onClose, onRunNow, onEdit }: Props) {
  return (
    <Drawer
      open={!!s}
      width={720}
      title={s ? `定时任务：${s.name}` : ''}
      onClose={onClose}
      extra={s && (
        <>
          <Button icon={<Play className="size-3.5" />} onClick={() => onRunNow(s)}>立即运行</Button>
          <Button variant="primary" onClick={() => onEdit(s)}>编辑</Button>
        </>
      )}
    >
      {s && (
        <Tabs defaultValue="detail" className="gap-3">
          <TabsList variant="line" className="w-full justify-start">
            <TabsTrigger value="detail" className="flex-none px-2.5">详情</TabsTrigger>
            <TabsTrigger value="fires" className="flex-none px-2.5">触发记录</TabsTrigger>
          </TabsList>

          <TabsContent value="detail" className="flex flex-col gap-4">
            <InfoList>
              <InfoItem label="工作流"><ResourceLink type="workflow" id={s.workflow_id} name={s.workflow_name || `#${s.workflow_id}`} showIcon /></InfoItem>
              <InfoItem label="状态"><StatusTag domain="enabled" value={s.is_enabled} /></InfoItem>
              <InfoItem label="执行计划"><CronCell row={s} /></InfoItem>
              <InfoItem label="下次运行"><NextRunCell row={s} schedulerRunning={schedulerRunning} /></InfoItem>
              <InfoItem label="最近运行">
                {s.last_run_at ? (
                  <span className="inline-flex items-center gap-1.5">
                    {s.last_run_id && <Link to={`/runs/${s.last_run_id}`} className="text-primary hover:underline">#{s.last_run_id}</Link>}
                    <StatusTag domain="run" value={s.last_run_status} />
                    <TimeCell value={s.last_run_at} />
                  </span>
                ) : '-'}
              </InfoItem>
              <InfoItem label="创建人">{s.username || '-'}</InfoItem>
              <InfoItem label="创建时间" wide><TimeCell value={s.created_at} /></InfoItem>
            </InfoList>

            <JsonView title="固定输入" value={s.input} maxHeight={200} />

            <section className="flex flex-col gap-2">
              <h3 className="m-0 text-[13px] font-semibold text-foreground">
                定时触发的运行记录
                <span className="ml-2 text-[12px] font-normal text-muted-foreground">只列本任务触发的运行</span>
              </h3>
              {/* 按 schedule_id 过滤：同一工作流挂多个任务时，按 workflow_id + source=schedule 会把它们混在一起 */}
              <RunsTable filters={{ schedule_id: s.id }} pageSize={5} />
            </section>
          </TabsContent>

          <TabsContent value="fires">
            {/* Radix 只挂载当前页签的内容：切到「触发记录」才发起第一次请求 */}
            <ScheduleFiresTab scheduleId={s.id} />
          </TabsContent>
        </Tabs>
      )}
    </Drawer>
  )
}
