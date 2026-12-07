/**
 * The open work order and its draft. An edit shows at once and is saved a moment after the last keystroke, to
 * the order it was made in, even when another order is open by then; a save waits for the one before it, and
 * the answer for an order that is no longer open changes nothing on screen. `flush` writes what waits and
 * resolves with the open order as saved — whatever acts on the order on the server (a dry run, Start) calls it
 * first, so it never acts on an older draft than the one shown. A save that fails keeps its edit waiting.
 */
import { useCallback, useRef, useState } from 'react'

import { workOrderApi, type Draft, type WorkOrder } from './workOrderApi'

/** How long after the last keystroke a draft is saved. */
export const SAVE_AFTER_MS = 600

const message = (e: unknown): string => (e instanceof Error ? e.message : String(e))

export interface WorkOrderDraft {
  order: WorkOrder | null
  draft: Draft
  /** Edits of the open order not saved yet. */
  dirty: boolean
  /** Open this order (or none), its draft as saved. */
  show: (o: WorkOrder | null) => void
  edit: (patch: Draft, now?: boolean) => void
  flush: () => Promise<WorkOrder | null>
  /** Drop what waits to be saved (the order is put away). */
  discard: () => void
}

/** `onSaved` runs after every save, for the list beside the order (its titles). */
export function useWorkOrderDraft(onError: (message: string) => void, onSaved?: () => void): WorkOrderDraft {
  const [order, setOrder] = useState<WorkOrder | null>(null)
  const [draft, setDraft] = useState<Draft>({})
  const [dirty, setDirty] = useState(false)
  const current = useRef<WorkOrder | null>(null)
  const pending = useRef<{ id: string; patch: Draft } | null>(null)
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const saving = useRef<Promise<unknown>>(Promise.resolve())

  const keep = useCallback((o: WorkOrder | null) => {
    current.current = o
    setOrder(o)
  }, [])

  const show = useCallback(
    (o: WorkOrder | null) => {
      keep(o)
      setDirty(false)
      setDraft(
        o
          ? { title: o.title, selection: o.selection, intent: o.intent, plan: o.plan, ambiguous: o.ambiguous }
          : {}
      )
    },
    [keep]
  )

  const flush = useCallback(async (): Promise<WorkOrder | null> => {
    if (timer.current) clearTimeout(timer.current)
    timer.current = null
    const next = pending.current
    pending.current = null
    setDirty(false)
    const run = saving.current.then(async () => {
      if (!next) return
      try {
        const saved = await workOrderApi.update(next.id, next.patch)
        if (saved.id === current.current?.id) keep(saved)
        onSaved?.()
      } catch (e) {
        // Not saved: the edit waits again, under any made since, and the order shown stays unsaved — the next
        // flush tries it again instead of acting on the order as it was.
        const since = pending.current
        if (!since || since.id === next.id) {
          pending.current = { id: next.id, patch: { ...next.patch, ...since?.patch } }
          if (next.id === current.current?.id) setDirty(true)
        }
        throw e
      }
    })
    saving.current = run.catch(() => undefined)
    await run
    return current.current
  }, [keep, onSaved])

  const edit = useCallback(
    (patch: Draft, now = false): void => {
      const id = current.current?.id
      if (!id) return
      setDraft((d) => ({ ...d, ...patch }))
      // Edits of an order opened before go to that order, now.
      if (pending.current && pending.current.id !== id)
        void flush().catch((e: unknown) => onError(message(e)))
      pending.current = { id, patch: { ...pending.current?.patch, ...patch } }
      setDirty(true)
      if (timer.current) clearTimeout(timer.current)
      timer.current = setTimeout(
        () => void flush().catch((e: unknown) => onError(message(e))),
        now ? 0 : SAVE_AFTER_MS
      )
    },
    [flush, onError]
  )

  const discard = useCallback(() => {
    if (timer.current) clearTimeout(timer.current)
    timer.current = null
    pending.current = null
    setDirty(false)
  }, [])

  return { order, draft, dirty, show, edit, flush, discard }
}
