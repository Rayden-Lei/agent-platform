import { useEffect } from 'react'
import { X } from 'lucide-react'
import { closeEmbed, postToHost } from '../../utils/embed'
import Button from '../ui/Button'

// 悬浮气泡里对话头部的关闭按钮（docs/15 PB-08）。挂上时告诉宿主页的 embed.js "页面里能关了"，它才收起手机全屏时的气泡按钮；
// 卸掉或页面离开时收回，免得密码页、状态页、出错页这些没有头部的界面在全屏下关不掉。
export default function EmbedCloseButton() {
  useEffect(() => {
    const revoke = () => postToHost({ type: 'closable', value: false })
    postToHost({ type: 'closable', value: true })
    window.addEventListener('pagehide', revoke)
    return () => { window.removeEventListener('pagehide', revoke); revoke() }
  }, [])
  return <Button size="sm" variant="ghost" icon={<X className="size-4" />} onClick={closeEmbed} aria-label="关闭" />
}
