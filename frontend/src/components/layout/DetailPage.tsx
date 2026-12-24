import type { ReactNode } from 'react'
import { ArrowLeft } from 'lucide-react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { Skeleton } from '@/components/shadcn/skeleton'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/shadcn/tabs'
import ErrorState from '../common/ErrorState'
import Button from '../ui/Button'
import PageHeader, { type Crumb } from './PageHeader'

// 详情页骨架：一块页头面板（返回 + 面包屑 / 标题与操作 / 关键信息 / 页签），下面的页签内容是唯一滚动区；?tab= 深链。
export interface DetailTab { key: string; label: ReactNode; children: ReactNode }
interface Props {
  crumbs: Crumb[]
  title: ReactNode
  tags?: ReactNode
  meta?: { label: ReactNode; value: ReactNode }[]
  extra?: ReactNode
  tabs: DetailTab[]
  defaultTab?: string
  loading?: boolean
  error?: string | null
  onRetry?: () => void
  backTo: string
}

export default function DetailPage({ crumbs, title, tags, meta, extra, tabs, defaultTab, loading, error, onRetry, backTo }: Props) {
  const navigate = useNavigate()
  const [params, setParams] = useSearchParams()
  const activeKey = params.get('tab') || defaultTab || tabs[0]?.key
  const back = () => (window.history.length > 1 ? navigate(-1) : navigate(backTo))
  const setTab = (key: string) => {
    const next = new URLSearchParams(params)
    if (key === (defaultTab || tabs[0]?.key)) next.delete('tab')
    else next.set('tab', key)
    setParams(next, { replace: true })
  }

  return (
    <Tabs value={activeKey} onValueChange={setTab} className="flex min-h-0 flex-1 flex-col gap-0">
      <div className="detail-header shrink-0">
        <PageHeader
          crumbs={crumbs}
          before={<Button variant="ghost" size="sm" className="-ml-1.5 size-7 px-0" aria-label="返回" title="返回" onClick={back}><ArrowLeft className="size-4" /></Button>}
          title={loading ? <Skeleton className="h-6 w-48" /> : title}
          tags={tags}
          extra={extra}
        />
        {meta && meta.length > 0 && !loading && (
          // 一行「名称 值」顺排：原来每项两行、固定四列，第五项就要多占一整排
          <dl className="m-0 mt-2.5 flex flex-wrap items-center gap-x-6 gap-y-1.5 text-[13px]">
            {meta.map((m, i) => (
              <div key={i} className="flex min-w-0 max-w-full items-center gap-1.5">
                <dt className="shrink-0 text-muted-foreground">{m.label}</dt>
                <dd className="m-0 min-w-0 truncate text-foreground">{m.value}</dd>
              </div>
            ))}
          </dl>
        )}
        {!error && tabs.length > 0 && (
          // 页签多于一屏时横向滚动（窄屏上「版本历史」这类长标签会把整条顶出屏幕）；滚动条隐藏，边缘渐隐提示还能滑
          <div className="detail-tabs">
            <div className="detail-tabs-scroll">
              <TabsList variant="line" className="detail-tabs-list">
                {tabs.map((t) => <TabsTrigger key={t.key} value={t.key} className="detail-tab">{t.label}</TabsTrigger>)}
              </TabsList>
            </div>
          </div>
        )}
      </div>

      {error ? <ErrorState message={error} onRetry={onRetry} /> : tabs.map((t) => (
        <TabsContent key={t.key} value={t.key} className="detail-tab-body min-h-0 flex-1 overflow-auto">
          {t.children}
        </TabsContent>
      ))}
    </Tabs>
  )
}
