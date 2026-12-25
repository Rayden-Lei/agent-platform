import { useEffect, useRef } from 'react'

// 画布快捷键：撤销 / 重做 / 复制 / 粘贴 / 原地复制 / 保存。焦点在输入框里时不接管（保存除外），那里的 Ctrl+Z、Ctrl+C 归文字编辑。
interface Actions {
  undo: () => void
  redo: () => void
  copy: () => boolean
  paste: () => boolean
  duplicate: () => boolean
  save: () => void
}

const isTyping = (target: EventTarget | null) =>
  target instanceof HTMLElement && (target.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName))

export function useCanvasShortcuts(actions: Actions) {
  const ref = useRef(actions)
  useEffect(() => { ref.current = actions })
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (!(e.metaKey || e.ctrlKey) || e.altKey || e.isComposing) return
      const key = e.key.toLowerCase()
      const a = ref.current
      if (key === 's' && !e.shiftKey) { e.preventDefault(); a.save(); return }
      // 弹窗或抽屉开着时按键归它；选中了页面上的一段文字时 Ctrl+C 是复制文字
      if (isTyping(e.target) || document.querySelector('[role=dialog], [role=alertdialog]')) return
      if (key === 'z') { e.preventDefault(); if (e.shiftKey) a.redo(); else a.undo(); return }
      if (key === 'y') { e.preventDefault(); a.redo(); return }
      if (e.shiftKey) return
      if (key === 'c' && window.getSelection()?.toString()) return
      if ((key === 'c' && a.copy()) || (key === 'v' && a.paste())) e.preventDefault()
      if (key === 'd') { e.preventDefault(); a.duplicate() } // 不论有没有选中都拦：浏览器默认是加书签
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [])
}
