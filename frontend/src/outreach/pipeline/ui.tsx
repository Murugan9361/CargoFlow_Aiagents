/** Small pieces shared by the Outreach pipeline pages. Styles live in pipeline.css, scoped under .outreach. */
import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode, type RefObject } from 'react'
import { useOutreach } from './DataContext'
import type { Tone } from './model'

/** green = sent/OK, amber = pending/review, red = bounced, blue = info, grey = neutral. */
export function Chip({ tone, children, title }: { tone: Tone; children: ReactNode; title?: string }) {
  return (
    <span className={`os-chip os-${tone}`} title={title}>
      {children}
    </span>
  )
}

export function PageIntro({
  title,
  description,
  children,
}: {
  title: string
  description: string
  children?: ReactNode
}) {
  return (
    <div className="os-intro">
      <div>
        <h3>{title}</h3>
        <p className="small mut">{description}</p>
      </div>
      {children && <div className="ob-actions">{children}</div>}
    </div>
  )
}

/** Opens or closes a native <dialog>. jsdom has no showModal; the open attribute stands in there. */
function useDialog(ref: RefObject<HTMLDialogElement | null>, open: boolean) {
  useEffect(() => {
    const d = ref.current
    if (!d) return
    if (open && !d.open) {
      if (typeof d.showModal === 'function') d.showModal()
      else d.setAttribute('open', '')
    }
    if (!open && d.open) {
      if (typeof d.close === 'function') d.close()
      else d.removeAttribute('open')
    }
  }, [ref, open])
}

/** A right-hand panel on a native <dialog>: Esc and the close button close it, focus stays inside. */
export function SidePanel({
  title,
  open,
  onClose,
  children,
}: {
  title: string
  open: boolean
  onClose: () => void
  children: ReactNode
}) {
  const ref = useRef<HTMLDialogElement>(null)
  useDialog(ref, open)
  return (
    <dialog
      ref={ref}
      className="os-panel"
      aria-label={title}
      onClose={onClose}
      onClick={(e) => e.target === e.currentTarget && onClose()}
    >
      {open && (
        <div className="os-panel-body">
          <header className="os-panel-head">
            <h3>{title}</h3>
            <button type="button" className="ghost" onClick={onClose}>
              Close
            </button>
          </header>
          {children}
        </div>
      )}
    </dialog>
  )
}

/** A button that asks first: a dialog says what will happen, and the action runs only on Confirm. */
export function ConfirmButton({
  label,
  title,
  children,
  onConfirm,
  disabled,
  busy,
  className = 'btn',
  confirmLabel = 'Confirm',
  canConfirm = true,
  hint,
}: {
  label: ReactNode
  title: string
  children: ReactNode
  onConfirm: () => void
  disabled?: boolean
  busy?: boolean
  className?: string
  confirmLabel?: string
  canConfirm?: boolean
  /** Shown as the button's tooltip: used to say why it is off. */
  hint?: string
}) {
  const ref = useRef<HTMLDialogElement>(null)
  const [open, setOpen] = useState(false)
  useDialog(ref, open)
  return (
    <>
      <button
        type="button"
        className={className}
        disabled={disabled || busy}
        title={hint}
        onClick={() => setOpen(true)}
      >
        {busy ? 'Working…' : label}
      </button>
      <dialog ref={ref} className="ob-dialog" aria-label={title} onClose={() => setOpen(false)}>
        {open && (
          <form
            method="dialog"
            className="stack"
            onSubmit={(e) => {
              e.preventDefault()
              setOpen(false)
              onConfirm()
            }}
          >
            <h3>{title}</h3>
            <div className="small">{children}</div>
            <div className="ob-actions">
              <button type="submit" className="btn" disabled={!canConfirm}>
                {confirmLabel}
              </button>
              <button type="button" className="ghost" onClick={() => setOpen(false)}>
                Cancel
              </button>
            </div>
          </form>
        )}
      </dialog>
    </>
  )
}

/** Label / value pairs. */
export function Facts({ rows }: { rows: { label: string; value: ReactNode }[] }) {
  return (
    <dl className="os-facts">
      {rows.map((r) => (
        <div key={r.label}>
          <dt>{r.label}</dt>
          <dd>{r.value}</dd>
        </div>
      ))}
    </dl>
  )
}

export function Search({
  value,
  onChange,
  placeholder,
}: {
  value: string
  onChange: (v: string) => void
  placeholder: string
}) {
  return (
    <label className="field ob-search">
      Search
      <input
        className="input"
        type="search"
        value={value}
        placeholder={placeholder}
        onChange={(e) => onChange(e.target.value)}
      />
    </label>
  )
}

export function Select<T extends string>({
  label,
  value,
  options,
  onChange,
  labels,
}: {
  label: string
  value: T | 'all'
  options: readonly T[]
  onChange: (v: T | 'all') => void
  labels?: Partial<Record<T, string>>
}) {
  return (
    <label className="field">
      {label}
      <select className="input" value={value} onChange={(e) => onChange(e.target.value as T | 'all')}>
        <option value="all">All</option>
        {options.map((o) => (
          <option key={o} value={o}>
            {labels?.[o] ?? o}
          </option>
        ))}
      </select>
    </label>
  )
}

/** Case-insensitive match: every word of the query appears in one of the given strings. */
export const matches = (q: string, ...fields: (string | null | undefined)[]) => {
  const words = q.trim().toLowerCase().split(/\s+/).filter(Boolean)
  const hay = fields.filter(Boolean).join(' ').toLowerCase()
  return words.every((w) => hay.includes(w))
}

/** Makes a table row open something on click or Enter/Space. */
export const rowProps = (open: () => void, label: string, extraClass = '') => ({
  tabIndex: 0,
  className: `os-row ${extraClass}`.trim(),
  'aria-label': label,
  onClick: open,
  onKeyDown: (e: KeyboardEvent) => {
    if (e.target !== e.currentTarget) return
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault()
      open()
    }
  },
})

/** An action: asks first (the dialog says what will happen), then runs. */
export function LiveButton({
  label,
  title,
  detail,
  onConfirm,
  busy,
  ghost,
  disabled,
  hint,
}: {
  label: ReactNode
  title: string
  detail: ReactNode
  onConfirm: () => void
  busy?: boolean
  ghost?: boolean
  disabled?: boolean
  /** Shown as the button's tooltip: used to say why it is off. */
  hint?: string
}) {
  return (
    <ConfirmButton
      label={label}
      title={title}
      onConfirm={onConfirm}
      busy={busy}
      disabled={disabled}
      hint={hint}
      className={ghost ? 'ghost' : 'btn'}
    >
      {detail}
    </ConfirmButton>
  )
}

/** The result or error of the last action on a page. */
export function ActionNote({ error, message }: { error: string | null; message: string | null }) {
  if (error)
    return (
      <div className="ob-note ob-note-bad" role="alert">
        {error}
      </div>
    )
  if (message)
    return (
      <div className="ob-note ob-note-ok" role="status">
        {message}
      </div>
    )
  return null
}

/** Ticks rows for an action. Lead rows use leadIds, drafts emailIds. */
export function useRowSelection(kind: 'leadIds' | 'emailIds') {
  const { selection, select } = useOutreach()
  const ids = selection[kind]
  const has = (id: number) => ids.includes(id)
  const toggle = (id: number) => select({ [kind]: has(id) ? ids.filter((x) => x !== id) : [...ids, id] })
  const setAll = (all: number[], on: boolean) => select({ [kind]: on ? all : [] })
  return { ids, has, toggle, setAll }
}

/** "3 selected · Clear", and the actions for the selected rows. */
export function SelectionBar({ count, children }: { count: number; children?: ReactNode }) {
  const { clearSelection } = useOutreach()
  if (!count) return null
  return (
    <div className="os-selbar" role="status">
      <span>
        <b>{count}</b> selected
      </span>
      {children}
      <button type="button" className="ghost" onClick={clearSelection}>
        Clear
      </button>
    </div>
  )
}

export function CheckCell({
  label,
  checked,
  onChange,
  disabled,
  title,
}: {
  label: string
  checked: boolean
  onChange: () => void
  disabled?: boolean
  /** Says why the box is off. */
  title?: string
}) {
  return (
    <td className="os-check" onClick={(e) => e.stopPropagation()}>
      <input
        type="checkbox"
        aria-label={label}
        checked={checked}
        disabled={disabled}
        title={title}
        onChange={onChange}
      />
    </td>
  )
}

/** The header cell that ticks every row shown. */
export function CheckAll({
  label,
  ids,
  selected,
  setAll,
}: {
  label: string
  ids: number[]
  selected: number[]
  setAll: (ids: number[], on: boolean) => void
}) {
  const all = ids.length > 0 && ids.every((i) => selected.includes(i))
  return (
    <th scope="col" className="os-check">
      <input type="checkbox" aria-label={label} checked={all} onChange={() => setAll(ids, !all)} />
    </th>
  )
}
