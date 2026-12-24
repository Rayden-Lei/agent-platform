import Notice from '../common/Notice'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/shadcn/tabs'
import { Skeleton } from '@/components/shadcn/skeleton'
import type { AgentShare } from '../../api'
import type { useEmbedOrigins } from '../../hooks/useEmbedOrigins'
import Button from '../ui/Button'
import { CodeText, Snippet } from './apiDocParts'
import { bubbleSnippet, iframeSnippet } from './embedSnippets'

// "发布渠道 → 嵌入网站"（docs/15 PB-08）：把分享页放进别的网站，给悬浮气泡与 iframe 两种代码。
// 用的就是上面那条分享链接：开关、访问方式、限额都跟着它走，这里不另设一套。放行名单由页面查好传入，本组件不发请求。
interface Props {
  share: AgentShare | null
  agentName: string
  origins: ReturnType<typeof useEmbedOrigins>
}

// 能不能嵌、嵌了会怎样，只说现在这条链接真实的情况
function OriginsNotice({ origins }: { origins: Props['origins'] }) {
  if (origins.error) {
    return <Notice title="没查到放行了哪些网站" action={<Button size="sm" onClick={() => origins.reload()}>重试</Button>}>{origins.error}</Notice>
  }
  if (!origins.data) return <Skeleton className="h-10 w-full" />
  if (!origins.data.restricted) return <Notice tone="info" title="当前部署没有限制嵌入来源，任何网站都能嵌入">开发服务器就是这样；正式部署会限制。</Notice>
  if (origins.data.origins.length === 0) {
    return (
      <Notice title="还没有放行任何网站，现在嵌到别的网站会被浏览器拦下">
        把你的网站地址（如 https://www.example.com）交给运维加进放行名单，做法见《运行与部署》的“放行网站嵌入”；改完刷新本页就能看到。
      </Notice>
    )
  }
  return (
    <Notice tone="success" title="这些网站可以嵌入，其他网站会被浏览器拦下">
      <span className="flex flex-wrap gap-1.5 pt-1">{origins.data.origins.map((o) => <CodeText key={o}>{o}</CodeText>)}</span>
    </Notice>
  )
}

export default function EmbedCard({ share, agentName, origins }: Props) {
  if (!share) return null // 加载与失败由上面的分享链接卡片说明，这里不重复
  const url = share.code ? share.share_url || `${window.location.origin}/s/${share.code}` : null
  return (
    <section className="flex flex-col rounded-xl border border-border bg-card">
      <div className="border-b border-border px-3.5 py-2.5"><h3 className="m-0 text-[13px] font-semibold text-foreground">嵌入网站</h3></div>
      <div className="flex flex-col gap-3 p-3.5">
        <p className="m-0 text-[13px] leading-relaxed text-muted-foreground">
          把这个智能体放进你的网站。用的是上面的分享链接：访问方式、有效期与限额都跟着它走，关闭分享后嵌入的对话也会停用。
        </p>
        {!share.is_enabled || !url || !share.code ? (
          <Notice tone="info" title="先开启上面的分享链接，再来这里取嵌入代码" />
        ) : (
          <>
            <OriginsNotice origins={origins} />
            {share.access_mode === 'login' && (
              <Notice title="分享链接现在是「仅登录用户」">访客在你的网站里不能直接对话，要点开新窗口登录平台。给外部访客用请改成「公开」。</Notice>
            )}
            {url.startsWith('http://') && (
              <Notice title="平台地址是 http">你的网站如果是 https，浏览器会拦下 http 的内容，嵌入不会显示。</Notice>
            )}
            <Tabs defaultValue="bubble">
              <TabsList>
                <TabsTrigger value="bubble">悬浮气泡</TabsTrigger>
                <TabsTrigger value="iframe">页面内嵌</TabsTrigger>
              </TabsList>
              <TabsContent value="bubble" className="flex flex-col gap-2">
                <p className="m-0 text-[12.5px] leading-relaxed text-muted-foreground">
                  贴到网页的 <code className="font-mono">&lt;/body&gt;</code> 前面，右下角会出现一个对话按钮，点开才加载对话。
                  想放左下角加 <code className="font-mono">data-position="left"</code>，换按钮颜色加 <code className="font-mono">data-color="#0f766e"</code>。
                </p>
                <Snippet code={bubbleSnippet(url, share.code, agentName)} label="悬浮气泡代码" />
              </TabsContent>
              <TabsContent value="iframe" className="flex flex-col gap-2">
                <p className="m-0 text-[12.5px] leading-relaxed text-muted-foreground">贴到想显示对话的位置，宽高按你的页面改。</p>
                <Snippet code={iframeSnippet(url, agentName)} label="页面内嵌代码" />
              </TabsContent>
            </Tabs>
          </>
        )}
      </div>
    </section>
  )
}
