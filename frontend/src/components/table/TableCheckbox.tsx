// 表格的勾选框。视觉 16×16，用伪元素把可点区域扩到 32×32：表格密集，直接放大按钮会撑开行高。
interface Props {
  checked: boolean
  indeterminate?: boolean
  onChange: () => void
  label: string
}

export default function TableCheckbox({ checked, indeterminate, onChange, label }: Props) {
  const filled = checked || indeterminate
  return (
    <button
      type="button"
      role="checkbox"
      aria-checked={indeterminate && !checked ? 'mixed' : checked}
      aria-label={label}
      onClick={(e) => { e.stopPropagation(); onChange() }}
      className="relative flex size-4 shrink-0 items-center justify-center rounded-[4px] transition-colors after:absolute after:-inset-2 after:content-['']"
      style={{
        background: filled ? 'var(--accent)' : 'var(--bg-elev)',
        border: `1px solid ${filled ? 'var(--accent)' : 'var(--border-strong)'}`,
      }}
    >
      {indeterminate && !checked ? (
        <span className="block h-[1.5px] w-2 rounded-full" style={{ background: 'var(--accent-fg)' }} />
      ) : checked ? (
        <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="var(--accent-fg)" strokeWidth="3.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="M4 12l6 6L20 6" />
        </svg>
      ) : null}
    </button>
  )
}
