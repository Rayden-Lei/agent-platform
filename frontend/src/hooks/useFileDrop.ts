import { useRef, useState, type DragEvent } from 'react'

const hasFiles = (e: DragEvent) => Array.from(e.dataTransfer.types).includes('Files')

/** 把文件拖到某个区域：返回是否正悬停在上面，以及挂到该区域根元素上的事件。onFiles 不传时完全不接管拖放。 */
export function useFileDrop(onFiles?: (files: File[]) => void) {
  const [active, setActive] = useState(false)
  // 拖过子元素时父元素会反复收到 enter / leave，靠计数判断是不是真的离开了
  const depth = useRef(0)
  if (!onFiles) return { active: false, handlers: {} }
  return {
    active,
    handlers: {
      onDragEnter: (e: DragEvent) => { if (hasFiles(e)) { depth.current += 1; setActive(true) } },
      // 不阻止默认行为，浏览器会直接打开这个文件、把页面顶掉
      onDragOver: (e: DragEvent) => { if (hasFiles(e)) e.preventDefault() },
      onDragLeave: (e: DragEvent) => {
        if (!hasFiles(e)) return
        depth.current = Math.max(0, depth.current - 1)
        if (depth.current === 0) setActive(false)
      },
      onDrop: (e: DragEvent) => {
        if (!hasFiles(e)) return
        e.preventDefault()
        depth.current = 0
        setActive(false)
        onFiles(Array.from(e.dataTransfer.files))
      },
    },
  }
}
