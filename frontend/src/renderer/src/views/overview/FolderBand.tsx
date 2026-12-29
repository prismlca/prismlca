import { useEffect, useState } from 'react'
import { AddIcon, ChevronIcon, FolderIcon, PencilIcon, TrashIcon } from '../../components/icons'
import { errMsg } from '../../lib/errors'

/** What a person can do with a folder. Unsorted has none of it: it is where a model is when it is nowhere,
 *  not a thing to name, move or remove. */
export interface FolderActs {
  /** Resolves once the folder has the name. */
  onRename: (name: string) => Promise<void>
  onDelete: () => void
  /** Create a folder in this one; absent on the last level. */
  onAdd?: () => void
  onDragStart: () => void
  onDragEnd: () => void
}

/**
 * The heading of one group of the model list: a folder, or Unsorted.
 *
 * The whole band toggles, the same way a parameter group's does — a header with buttons inside it cannot
 * itself be a button, so the chevron stays the real control for the keyboard and everything else stops the
 * click travelling. Dragging the band moves the folder.
 */
export default function FolderBand({
  name,
  count,
  expanded,
  dragging,
  onToggle,
  acts
}: {
  name: string
  count: number
  expanded: boolean
  /** This folder is the one in the air. */
  dragging?: boolean
  onToggle: () => void
  acts?: FolderActs
}): JSX.Element {
  /** The name being typed; null = not renaming. Controlled, so a re-render of the list cannot put the old
   *  name back underneath what has been typed. */
  const [typed, setTyped] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const renaming = typed !== null

  const startRename = (): void => setTyped(name)
  const discard = (): void => {
    setTyped(null)
    setErr(null)
  }
  const commit = (): void => {
    const next = (typed ?? '').trim()
    if (!acts || !next || next === name) return discard()
    setErr(null)
    acts.onRename(next).then(discard, (e) => setErr(errMsg(e)))
  }

  // Clicking away from the field discards, the same as ✕: "somewhere else" means somewhere that is neither
  // ✓ nor ✕. `pointerdown` on the way in, so the decision is made before the click lands.
  useEffect(() => {
    if (!renaming) return
    const away = (e: PointerEvent): void => {
      if ((e.target as HTMLElement | null)?.closest?.('.ov-folder-renaming')) return
      setTyped(null)
      setErr(null)
    }
    document.addEventListener('pointerdown', away, true)
    return () => document.removeEventListener('pointerdown', away, true)
  }, [renaming])

  /** A button inside the band: its click is its own, not the band's. */
  const own =
    (fn: () => void) =>
    (e: React.MouseEvent): void => {
      e.stopPropagation()
      fn()
    }

  return (
    <>
      <div
        className={`ov-folder-h${acts ? '' : ' loose'}${dragging ? ' dragging' : ''}`}
        onClick={onToggle}
        draggable={!!acts && !renaming}
        onDragStart={(e) => {
          if (!acts) return
          acts.onDragStart()
          e.dataTransfer.effectAllowed = 'move'
          // Some platforms refuse a drag with no payload at all.
          e.dataTransfer.setData('text/plain', name)
        }}
        onDragEnd={acts?.onDragEnd}
      >
        <button
          className={`ov-folder-toggle${expanded ? ' open' : ''}`}
          onClick={own(onToggle)}
          title={expanded ? 'Collapse' : 'Expand'}
          aria-expanded={expanded}
        >
          <ChevronIcon />
        </button>
        <FolderIcon />
        {renaming ? (
          <span className="ov-folder-renaming">
            <input
              className="ov-folder-rename"
              autoFocus
              value={typed}
              onChange={(e) => {
                setTyped(e.target.value)
                setErr(null)
              }}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault()
                  commit()
                }
                if (e.key === 'Escape') discard()
              }}
              onClick={(e) => e.stopPropagation()}
            />
            {/* Discard first, confirm second — the same order and the same two buttons as renaming a
                model in its info sheet. Deliberately NO commit or discard on blur: that would throw the
                typed name away with nothing said. */}
            <button
              className="ov-model-act"
              title="Discard (Esc)"
              aria-label="Discard the new name"
              onClick={own(discard)}
            >
              ✕
            </button>
            <button
              className="ov-model-act ok"
              title="Rename (Enter)"
              aria-label="Rename the folder"
              onClick={own(commit)}
            >
              ✓
            </button>
          </span>
        ) : (
          <span className="ov-folder-name" onDoubleClick={acts ? own(startRename) : undefined}>
            {name}
          </span>
        )}
        <span className="ov-folder-count">{count}</span>
        {acts && !renaming ? (
          <span className="ov-folder-acts">
            {acts.onAdd ? (
              <button
                className="ov-model-act"
                title="New folder inside this one"
                aria-label="New subfolder"
                onClick={own(acts.onAdd)}
              >
                <AddIcon />
              </button>
            ) : null}
            <button
              className="ov-model-act"
              title="Rename this folder"
              aria-label="Rename folder"
              onClick={own(startRename)}
            >
              <PencilIcon />
            </button>
            <button
              className="ov-model-act danger"
              title="Delete this folder — what is in it is kept"
              aria-label="Delete folder"
              onClick={own(acts.onDelete)}
            >
              <TrashIcon />
            </button>
          </span>
        ) : null}
      </div>
      {err ? (
        <div className="ov-folder-err" role="alert">
          {err}
        </div>
      ) : null}
    </>
  )
}
