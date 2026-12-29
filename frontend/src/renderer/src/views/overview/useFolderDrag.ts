import { useEffect, useState, type DragEvent, type RefObject } from 'react'
import { useEdgeScroll } from './useEdgeScroll'

/** What is in the air: a model's card or a folder with everything in it. */
export type Dragged = { kind: 'model'; name: string } | { kind: 'folder'; id: string }

/** The place outside every folder: Unsorted for a model, the top level for a folder. No folder has this id. */
export const OUTSIDE = ''

/** Held over a shut folder this long, the pointer opens it: the way into a subfolder that is not on show. */
export const SPRING_MS = 700

export interface FolderDrag {
  dragged: Dragged | null
  /** The folder under the pointer, `OUTSIDE`, or null for no place to drop. */
  over: string | null
  /** Folders opened by holding the pointer over them, until the drag ends. They open beside what was open:
   *  the folder the drag started in has to stay on the page, or the card in the air loses its ground. */
  sprung: string[]
  start: (what: Dragged) => void
  end: () => void
  /** For the element that scrolls the list. */
  list: {
    onDragOver: (e: DragEvent) => void
    onDragLeave: (e: DragEvent) => void
    onDrop: (e: DragEvent) => void
  }
}

/**
 * Dragging models and folders within the model list.
 *
 * One pair of handlers on the list, not one per folder: folders lie inside each other, and every drop would
 * otherwise reach the folder meant and all those around it. The innermost element that says
 * `data-drop="<folder id>"` is the target. Beside all of them, a folder goes to the top level; a model has
 * no place there (Unsorted is one of the marked elements).
 */
export function useFolderDrag(
  listRef: RefObject<HTMLElement | null>,
  onPlace: (what: Dragged, target: string) => void
): FolderDrag {
  const [dragged, setDragged] = useState<Dragged | null>(null)
  const [over, setOver] = useState<string | null>(null)
  const [sprung, setSprung] = useState<string[]>([])
  const edge = useEdgeScroll(listRef)

  const itself = dragged?.kind === 'folder' && dragged.id === over
  useEffect(() => {
    if (!over || itself) return
    const timer = setTimeout(() => setSprung((s) => (s.includes(over) ? s : [...s, over])), SPRING_MS)
    return () => clearTimeout(timer)
  }, [over, itself])

  const end = (): void => {
    edge.stop()
    setDragged(null)
    setOver(null)
    setSprung([])
  }

  const targetOf = (e: DragEvent): string | null => {
    const marked = (e.target as Element | null)?.closest?.('[data-drop]')
    return marked?.getAttribute('data-drop') ?? (dragged?.kind === 'folder' ? OUTSIDE : null)
  }

  return {
    dragged,
    over,
    sprung,
    start: setDragged,
    end,
    list: {
      onDragOver: (e) => {
        if (!dragged) return
        edge.near(e.clientY)
        const target = targetOf(e)
        setOver(target)
        if (target !== null) e.preventDefault() // without this the drop never fires — the default is "reject"
      },
      onDragLeave: (e) => {
        if (e.currentTarget.contains(e.relatedTarget as Node | null)) return // still within the list
        edge.stop()
        setOver(null)
      },
      onDrop: (e) => {
        if (!dragged) return
        e.preventDefault()
        const target = targetOf(e)
        end()
        if (target !== null) onPlace(dragged, target)
      }
    }
  }
}
