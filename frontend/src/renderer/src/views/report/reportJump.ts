/**
 * "Open the Report page at this chapter" — a request from outside the page (an assistant's
 * `canvas_view` action="open_page"), and the two places that carry it out.
 *
 * The page may not be mounted when the request arrives, and it selects its report from persisted
 * state, so the target waits here until both halves have acted on it: the page picks the report
 * (`useReportJump`) and the chapter list scrolls to the row and marks it for a moment
 * (`useChapterJump`). Nothing is opened for editing — a jump shows where, it never touches a draft.
 */
import { useEffect, useRef, useState, useSyncExternalStore } from 'react'

export interface ReportJump {
  /** The model the report belongs to — a target for another model is not this page's. */
  database: string
  report: string
  chapter?: string
}

let pending: ReportJump | null = null
const listeners = new Set<() => void>()

function set(next: ReportJump | null): void {
  pending = next
  for (const notify of listeners) notify()
}

function subscribe(notify: () => void): () => void {
  listeners.add(notify)
  return () => listeners.delete(notify)
}

/** Ask the Report page to show this report, scrolled to this chapter. */
export function requestReportJump(target: ReportJump): void {
  set({ ...target })
}

/** The request nobody has finished yet — for tests and for the two hooks below. */
export function pendingReportJump(): ReportJump | null {
  return pending
}

/**
 * The page's half: switch to the full-report tab and select the report. A report the list does not
 * hold yet (created a moment ago) is looked for once; one that is still not there is dropped.
 */
export function useReportJump(deps: {
  activeDb: string | null
  /** The model whose report list has loaded, see Report.tsx `listedFor`. */
  listedFor: string | null
  stored: { id: string }[]
  reload: () => Promise<unknown> | void
  showFull: () => void
  select: (id: string) => void
}): void {
  const target = useSyncExternalStore(subscribe, pendingReportJump)
  const { activeDb, listedFor, stored, reload, showFull, select } = deps
  /** The target the list is being re-read for, and the one it has been re-read for. */
  const asking = useRef<ReportJump | null>(null)
  const [looked, setLooked] = useState<ReportJump | null>(null)
  useEffect(() => {
    if (!target || target.database !== activeDb || listedFor !== activeDb) return
    if (stored.some((r) => r.id === target.report)) {
      showFull()
      select(target.report)
      // The chapter half finishes it; without a chapter there is nothing left to do.
      if (!target.chapter) set(null)
    } else if (asking.current !== target) {
      asking.current = target
      void Promise.resolve(reload()).then(() => setLooked(target))
    } else if (looked === target) {
      // Re-read, and still not there: deleted meanwhile. Dropped, so it cannot fire on a later visit.
      set(null)
    }
  }, [target, activeDb, listedFor, stored, reload, showFull, select, looked])
}

/** How long a chapter row stays marked after a jump. */
const MARKED_MS = 2400

/**
 * The chapter list's half: once the list shows the target's report, scroll the chapter's row into
 * view and return its id for a moment, for the row to mark itself.
 */
export function useChapterJump(
  reportId: string,
  chapterIds: string[],
  rowOf: (chapterId: string) => HTMLElement | null
): string | null {
  const target = useSyncExternalStore(subscribe, pendingReportJump)
  // `n` makes a second jump to the same chapter a new mark, so it scrolls again.
  const [marked, setMarked] = useState<{ id: string; n: number } | null>(null)
  // Report ids are unique across models, so the id alone says the target is this list's report.
  const here = target && target.report === reportId && target.chapter ? target.chapter : null
  const present = here !== null && chapterIds.includes(here)
  useEffect(() => {
    if (!here || !present) return
    // Taken: the target is spent the moment the list has it, whatever happens to the row afterwards.
    set(null)
    setMarked((was) => ({ id: here, n: (was?.n ?? 0) + 1 }))
  }, [here, present])
  useEffect(() => {
    if (!marked) return
    // After the paint that made the page visible: a hidden page has no layout to scroll in.
    const frame = requestAnimationFrame(() => rowOf(marked.id)?.scrollIntoView({ block: 'center' }))
    const timer = setTimeout(() => setMarked((now) => (now === marked ? null : now)), MARKED_MS)
    return () => {
      cancelAnimationFrame(frame)
      clearTimeout(timer)
    }
    // `rowOf` reads a ref map and is a new function each render; the mark decides when to act.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [marked])
  return marked?.id ?? null
}
