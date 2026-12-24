// 上传前预检（服务端仍会再校验，不合规 400 / 413）：挡掉明显传不上去的文件，省得几十 MB 传完才被拒。
// 约束来自服务端的上传策略，知识库文档与对话附件各有一份
export interface UploadLimits { extensions: string[]; max_mb: number }

/** 返回不能上传的原因（带文件名），可以上传返回 null；策略还没取到时不拦，交给服务端 */
export function uploadProblem(file: File, limits?: UploadLimits | null): string | null {
  if (!limits) return null
  const ext = file.name.includes('.') ? file.name.split('.').pop()!.toLowerCase() : ''
  if (ext === 'xls') return `${file.name}：不支持 .xls（老版 Excel），请另存为 .xlsx 后上传`
  if (!limits.extensions.includes(ext)) return `${file.name}：不支持的文件类型，支持 ${limits.extensions.join('、')}`
  if (file.size > limits.max_mb * 1024 * 1024) return `${file.name}：超过 ${limits.max_mb} MB 上限`
  if (file.size === 0) return `${file.name}：文件是空的`
  return null
}
