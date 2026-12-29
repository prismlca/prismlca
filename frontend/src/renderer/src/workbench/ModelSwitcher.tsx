/**
 * The toolbar's "Active model" field: one line with the open model's name, and the quick switcher that
 * opens below it (ModelSwitcherPanel) on a click or on Ctrl+K. Its width never depends on the name, so the
 * buttons beside it stay where they are.
 *
 * The shortcut lives here because it is good exactly where the field is: a page without the field has no
 * listener. It works from a text field too — Ctrl+K means nothing there — except on a Mac, where it deletes
 * to the end of the line and only Cmd+K opens the switcher. With a dialog or a menu open it is silent, like
 * the canvas's keys.
 */
import { useCallback, useEffect, useId, useRef, useState } from 'react'
import type { DatabaseInfo } from '../lib/api'
import { ChevronIcon } from '../components/icons'
import ModelSwitcherPanel, { isSwitcherKey } from './ModelSwitcherPanel'

/** Open dialogs, and the menus of the canvas and the chat. */
const COVERED =
  '.modal-backdrop, .overlay, .wt-root, .ctx-backdrop, .node-menu, .hl-menu, .chat-plus-menu, [role="menu"]'
const isMac = (): boolean => /^Mac/.test(navigator.platform)

function isTextField(t: EventTarget | null): boolean {
  return t instanceof HTMLElement && (t.matches('input, textarea, select') || t.isContentEditable)
}

export interface ModelSwitcherProps {
  project: string
  databases: DatabaseInfo[]
  activeDb: string | null
  /** A write is under way: the model stays the one it is for. */
  busy?: boolean
  onPick: (name: string) => void
  onShowOverview: () => void
}

export default function ModelSwitcher(p: ModelSwitcherProps): JSX.Element {
  const { activeDb, busy = false } = p
  const [open, setOpen] = useState(false)
  const field = useRef<HTMLButtonElement>(null)
  /** What had the focus when the switcher opened: Escape gives it back. */
  const cameFrom = useRef<HTMLElement | null>(null)
  const panelId = useId()

  const show = (): void => {
    cameFrom.current = document.activeElement as HTMLElement | null
    setOpen(true)
  }
  const dismiss = useCallback((focus: 'back' | 'field' | 'leave'): void => {
    setOpen(false)
    if (focus === 'leave') return
    const back = focus === 'back' ? cameFrom.current : null
    ;(back && back !== document.body && back.isConnected ? back : field.current)?.focus()
  }, [])

  const onKey = useRef<(e: KeyboardEvent) => void>(() => {})
  onKey.current = (e) => {
    if (!isSwitcherKey(e)) return
    if (e.ctrlKey && isMac() && isTextField(e.target)) return
    if (busy || document.querySelector(COVERED)) return
    e.preventDefault()
    if (open) dismiss('back')
    else show()
  }
  useEffect(() => {
    const listen = (e: KeyboardEvent): void => onKey.current(e)
    window.addEventListener('keydown', listen)
    return () => window.removeEventListener('keydown', listen)
  }, [])

  // A write that starts while the list is open shuts it, as it locks the field.
  useEffect(() => {
    if (busy) setOpen(false)
  }, [busy])

  return (
    <span className="crumb">
      Model ·{' '}
      <button
        ref={field}
        type="button"
        className="model-switch"
        role="combobox"
        aria-label="Active model"
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
        title={activeDb ? `${activeDb}\nSwitch to another model (${isMac() ? 'Cmd' : 'Ctrl'}+K)` : undefined}
        disabled={busy}
        onClick={() => (open ? dismiss('field') : show())}
      >
        <span className="model-switch-name">{activeDb ?? 'Choose a model'}</span>
        <ChevronIcon />
      </button>
      {open && !busy ? (
        <ModelSwitcherPanel
          id={panelId}
          field={field}
          project={p.project}
          databases={p.databases}
          activeDb={activeDb}
          onDismiss={dismiss}
          onPick={(name) => {
            dismiss('field')
            if (name !== activeDb) p.onPick(name)
          }}
          onShowOverview={() => {
            dismiss('leave')
            p.onShowOverview()
          }}
        />
      ) : null}
    </span>
  )
}
