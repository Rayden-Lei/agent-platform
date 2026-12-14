import {
  CircleCheckIcon,
  InfoIcon,
  Loader2Icon,
  OctagonXIcon,
  TriangleAlertIcon,
} from "lucide-react"
import { Toaster as Sonner, type ToasterProps } from "sonner"
import { useTheme } from "@/store/theme"

// 提示条：替代 antd message。深色主题走 dark 模式，颜色全部取自设计 token。
// 按类型着色（richColors，2026-12-14 起）：成功是浅绿底绿字，失败 / 警告 / 提示同理各用自己的语义色。
// 白底提示条在白色页面上几乎没有存在感（"已复制"像一块空白卡片）。底色用语义色混进 --bg-elev 得到不透明的浅色，
// 不直接用 --success-soft 这类半透明令牌 —— 提示条浮在内容上，半透明会透出下面的文字。
const tone = (color: string) => ({
  bg: `color-mix(in srgb, var(${color}) 10%, var(--bg-elev))`,
  border: `color-mix(in srgb, var(${color}) 28%, var(--bg-elev))`,
  text: `var(${color})`,
})
const SUCCESS = tone("--success")
const INFO = tone("--info")
const WARNING = tone("--warning")
const ERROR = tone("--danger")

const Toaster = ({ ...props }: ToasterProps) => {
  const themeKey = useTheme((s) => s.theme)
  const dark = themeKey === "deep" || themeKey === "midnight"

  return (
    <Sonner
      theme={dark ? "dark" : "light"}
      richColors
      className="toaster group"
      icons={{
        success: <CircleCheckIcon className="size-4" />,
        info: <InfoIcon className="size-4" />,
        warning: <TriangleAlertIcon className="size-4" />,
        error: <OctagonXIcon className="size-4" />,
        loading: <Loader2Icon className="size-4 animate-spin" />,
      }}
      style={
        {
          "--normal-bg": "var(--bg-elev)",
          "--normal-text": "var(--fg)",
          "--normal-border": "var(--border)",
          "--border-radius": "var(--radius)",
          "--success-bg": SUCCESS.bg,
          "--success-border": SUCCESS.border,
          "--success-text": SUCCESS.text,
          "--info-bg": INFO.bg,
          "--info-border": INFO.border,
          "--info-text": INFO.text,
          "--warning-bg": WARNING.bg,
          "--warning-border": WARNING.border,
          "--warning-text": WARNING.text,
          "--error-bg": ERROR.bg,
          "--error-border": ERROR.border,
          "--error-text": ERROR.text,
        } as React.CSSProperties
      }
      {...props}
    />
  )
}

export { Toaster }
