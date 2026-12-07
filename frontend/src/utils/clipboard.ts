import { toast } from 'sonner'

// 复制到剪贴板并提示。http 下浏览器不提供剪贴板（navigator.clipboard 为空或拒绝），给出可见的失败提示，
// 调用处同时要把内容放在可手动选中的位置（docs/15 3.8：服务器目前只有 http）
/** 复制到剪贴板并提示结果；返回是否真的复制成功（调用方据此决定要不要把按钮切成"已复制"）。 */
export async function copyText(text: string, what = ''): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text)
    toast.success(`已复制${what}`)
    return true
  } catch {
    // http 下 navigator.clipboard 不存在（调用即抛 TypeError），Safari 失焦或权限被拒时 writeText 会 reject：都走这里
    toast.warning('浏览器不允许自动复制（http 下剪贴板不可用），请手动选中复制')
    return false
  }
}
