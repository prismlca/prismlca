/**
 * The open quick switcher: a search field over the models of the same folder and the ones opened last, or
 * over the hits once something is typed (modelChoices.ts decides which). Mounted while it is open, so each
 * opening starts with an empty search.
 *
 * Drawn in a portal and placed under the field, over the page: nothing moves when it opens. The focus stays
 * in the search field while the arrow keys mark a row (`aria-activedescendant`); Tab walks from the field to
 * the buttons ("Show all … in this folder", the Overview link) and round again, and does not leave the list.
 */
import {
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
  type KeyboardEvent,
  type RefObject
} from 'react'
import { createPortal } from 'react-dom'
import { pathLabel, type FolderNode } from '../../../shared/folderTree'
import { CheckIcon, SearchIcon } from '../components/icons'
import type { DatabaseInfo } from '../lib/api'
import { useAppSettings } from '../lib/appSettings'
import { fmtInt } from '../lib/format'
import { getFolders, reloadFolders, subscribeFolders } from '../lib/modelFolders'
import { recentModelsFor } from '../lib/recentModels'
import { useStepwise } from '../lib/useStepwise'
import { findChoices, modelChoices, SIBLINGS_SHOWN, startChoices, type ModelChoice } from './modelChoices'

/** Rows laid out per step (lib/useStepwise): a folder, and a search, can hold a thousand models. */
const ROW_STEP = 60
const WIDTH = 420
const EDGE = 8

/** Ctrl+K, or Cmd+K on a Mac: opens the switcher and shuts it (ModelSwitcher listens). */
export const isSwitcherKey = (
  e: Pick<globalThis.KeyboardEvent, 'ctrlKey' | 'metaKey' | 'altKey' | 'shiftKey' | 'key'>
): boolean => (e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === 'k'

/** A folder's path that gives up its beginning before its end: the last folder is what tells two apart. */
function FolderPath({ folder }: { folder: FolderNode }): JSX.Element {
  return (
    <span className="model-pick-path">
      {folder.around ? <span className="model-pick-around">{pathLabel(folder.around)}</span> : null}
      <span className="model-pick-last">
        {folder.around ? ' / ' : ''}
        {folder.folder.name}
      </span>
    </span>
  )
}

export default function ModelSwitcherPanel(p: {
  id: string
  field: RefObject<HTMLElement>
  project: string
  databases: DatabaseInfo[]
  activeDb: string | null
  /** Close: the focus goes back to where it was, to the toolbar field, or stays where a click put it. */
  onDismiss: (focus: 'back' | 'field' | 'leave') => void
  onPick: (name: string) => void
  onShowOverview: () => void
}): JSX.Element {
  const { field, activeDb, onDismiss } = p
  const [query, setQuery] = useState('')
  const [allSiblings, setAllSiblings] = useState(false)
  /** The marked model by name: the list can change under it when the folders come in. */
  const [marked, setMarked] = useState<string | null>(null)
  const [place, setPlace] = useState<{ left: number; top: number; width: number; maxHeight: number }>()
  const panel = useRef<HTMLDivElement>(null)
  const search = useRef<HTMLInputElement>(null)
  const listId = useId()

  const folders = useSyncExternalStore(subscribeFolders, getFolders)
  const { recentModels } = useAppSettings()
  // Read afresh on every opening: on a start straight into a model nobody else has asked for them yet.
  useEffect(() => {
    void reloadFolders()
  }, [])

  const searching = query.trim() !== ''
  const [step, sentinel] = useStepwise(ROW_STEP, `${allSiblings}\n${query}`)
  const choices = useMemo(() => modelChoices(p.databases, folders), [p.databases, folders])
  const hits = useMemo(() => (searching ? findChoices(choices, query) : []), [choices, query, searching])
  const start = useMemo(
    () =>
      startChoices(
        choices,
        activeDb,
        recentModelsFor(p.project, recentModels).map((r) => r.db),
        allSiblings
      ),
    [choices, activeDb, p.project, recentModels, allSiblings]
  )
  const long = searching ? hits : start.siblings
  const lead = long.slice(0, searching || allSiblings ? step : SIBLINGS_SHOWN)
  const recents = searching ? [] : start.recents
  const rows = [...lead, ...recents]
  const at = rows.findIndex((r) => r.name === marked)
  // While searching the best hit is marked until another one is: Enter opens it.
  const markedAt = at < 0 && searching && rows.length ? 0 : at
  const rowId = (i: number): string => `${listId}-${i}`

  useLayoutEffect(() => {
    const put = (): void => {
      const box = field.current?.getBoundingClientRect()
      if (!box) return
      const width = Math.min(Math.max(box.width, WIDTH), window.innerWidth - 2 * EDGE)
      const top = box.bottom + 4
      setPlace({
        left: Math.max(EDGE, Math.min(box.left, window.innerWidth - width - EDGE)),
        top,
        width,
        maxHeight: Math.max(160, Math.min(560, window.innerHeight - top - EDGE))
      })
    }
    put()
    search.current?.focus()
    window.addEventListener('resize', put)
    return () => window.removeEventListener('resize', put)
  }, [field])

  // In the capture phase: the canvas keeps its mouse presses to itself.
  useEffect(() => {
    const onPress = (e: Event): void => {
      const t = e.target as Node
      if (!panel.current?.contains(t) && !field.current?.contains(t)) onDismiss('leave')
    }
    document.addEventListener('pointerdown', onPress, true)
    return () => document.removeEventListener('pointerdown', onPress, true)
  }, [field, onDismiss])

  // The marked row stays in view, also the first hit a new search marks by itself; with none, the top.
  useEffect(() => {
    const list = panel.current?.querySelector('.model-switch-rows')
    const row = list?.querySelector('.model-pick.sel')
    if (row) row.scrollIntoView?.({ block: 'nearest' })
    else if (list) list.scrollTop = 0
  }, [marked, query])

  const onKeyDown = (e: KeyboardEvent): void => {
    // The page's own keys (undo, delete a process) act on what is behind the list: they end here.
    if (!isSwitcherKey(e)) e.stopPropagation()
    if (e.nativeEvent.isComposing) return
    if (e.key === 'Escape') {
      e.preventDefault()
      onDismiss('back')
    } else if (e.key === 'Tab') {
      e.preventDefault()
      const stops = [...(panel.current?.querySelectorAll<HTMLElement>('input, button') ?? [])]
      const from = stops.indexOf(document.activeElement as HTMLElement)
      stops[(from + (e.shiftKey ? -1 : 1) + stops.length) % stops.length]?.focus()
    } else if (e.target === search.current && (e.key === 'ArrowDown' || e.key === 'ArrowUp')) {
      e.preventDefault()
      const next = e.key === 'ArrowDown' ? Math.min(markedAt + 1, rows.length - 1) : Math.max(markedAt - 1, 0)
      if (rows[next]) setMarked(rows[next].name)
    } else if (e.target === search.current && e.key === 'Enter') {
      e.preventDefault()
      if (rows[markedAt]) p.onPick(rows[markedAt].name)
    }
  }

  const row = (c: ModelChoice, i: number, withPath: boolean): JSX.Element => (
    <div
      key={c.name}
      id={rowId(i)}
      role="option"
      aria-selected={i === markedAt}
      aria-current={c.name === activeDb ? 'true' : undefined}
      className={`model-pick${i === markedAt ? ' sel' : ''}`}
      title={c.path ? `${c.name}\n${c.path}` : c.name}
      onMouseDown={(e) => e.preventDefault()} // the search field keeps the focus
      onClick={() => p.onPick(c.name)}
    >
      <span className="model-pick-mark">{c.name === activeDb ? <CheckIcon /> : null}</span>
      <span className="model-pick-name">{c.name}</span>
      {withPath && c.folder ? <FolderPath folder={c.folder} /> : null}
    </div>
  )

  const more = lead.length < long.length
  return createPortal(
    <div
      ref={panel}
      id={p.id}
      className="model-switch-panel"
      role="dialog"
      aria-label="Switch model"
      style={place}
      onKeyDown={onKeyDown}
    >
      <div className="model-switch-search">
        <SearchIcon />
        <input
          ref={search}
          role="combobox"
          aria-label="Find a model"
          aria-autocomplete="list"
          aria-expanded={rows.length > 0}
          aria-controls={listId}
          aria-activedescendant={markedAt >= 0 ? rowId(markedAt) : undefined}
          placeholder="Find a model…"
          spellCheck={false}
          value={query}
          onChange={(e) => {
            setQuery(e.target.value)
            setMarked(null)
          }}
        />
      </div>
      <div className="model-switch-rows">
        <div id={listId} role="listbox" aria-label="Models">
          {searching ? (
            lead.map((c, i) => row(c, i, true))
          ) : (
            <>
              {start.folder ? (
                <div role="group" aria-label="Same folder">
                  <div className="model-switch-h" title={pathLabel(start.folder)}>
                    <b>Same folder</b> · <FolderPath folder={start.folder} />
                  </div>
                  {lead.map((c, i) => row(c, i, false))}
                  {more && !allSiblings ? (
                    <button
                      type="button"
                      className="model-switch-more"
                      onClick={() => {
                        setAllSiblings(true)
                        search.current?.focus() // this button goes with the click
                      }}
                    >
                      Show all {fmtInt(long.length)} in this folder
                    </button>
                  ) : null}
                </div>
              ) : null}
              {more && allSiblings ? <div ref={sentinel} aria-hidden="true" /> : null}
              {recents.length ? (
                <div role="group" aria-label="Last models">
                  <div className="model-switch-h">
                    <b>Last models</b>
                  </div>
                  {recents.map((c, i) => row(c, lead.length + i, true))}
                </div>
              ) : null}
            </>
          )}
          {more && searching ? <div ref={sentinel} aria-hidden="true" /> : null}
        </div>
        {rows.length === 0 ? (
          <div className="model-switch-empty" role="status">
            {searching ? 'No model matches.' : 'Type to search all models of this workspace.'}
          </div>
        ) : null}
      </div>
      <button type="button" className="model-switch-all" onClick={p.onShowOverview}>
        Show all on the Overview
      </button>
    </div>,
    document.body
  )
}
