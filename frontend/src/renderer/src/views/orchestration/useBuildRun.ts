/**
 * Build models for the checked products: first what the run would hold back and how far over its budget
 * it can end at most (asked of the main process, said in a confirmation, BuildDialog.tsx), planned anew for
 * each change of its pilots, then — on Build models — the run itself, started in the main process.
 */
import { useRef, useState } from 'react'

import type { PilotChoice, RunPreview, RunStart } from '../../../../shared/orchestration'
import { PROVIDER_CAPS } from '../../../../shared/providerCaps'
import { useAppSettings } from '../../lib/appSettings'

/** The run a person is asked about: what it would do with the pilots chosen so far. */
export interface AskedRun {
  ids: string[]
  preview: RunPreview
  choice: PilotChoice[]
  /** A changed choice is being planned; the preview is still the one before it. */
  planning: boolean
  /** Why the last change of the pilots was not taken. */
  error?: string
}

export interface BuildRun {
  /** Why Build models cannot be clicked now, or null. */
  blocked: string | null
  /** The provider the run will use, by name. */
  provider: string | undefined
  /** Ask for the confirmation of a run over these products. */
  ask: (productIds: string[]) => Promise<void>
  asked: AskedRun | null
  /** Plan the asked run with these pilots. */
  choose: (choice: PilotChoice[]) => Promise<void>
  /** Start the asked run. */
  start: () => void
  close: () => void
}

const text = (e: unknown): string => (e instanceof Error ? e.message : String(e))

export function useBuildRun(
  portfolioId: string,
  on: { started: (out: RunStart) => void; failed: (e: unknown) => void }
): BuildRun {
  // The provider the run will use: the one Settings names when it starts (main/orchestration/scheduler.ts).
  const provider = PROVIDER_CAPS[useAppSettings().provider ?? 'openrouter']?.name
  const [starting, setStarting] = useState(false)
  const [asked, setAsked] = useState<AskedRun | null>(null)
  // The question an answer belongs to: one that arrives after its dialog was closed changes nothing.
  const question = useRef(0)

  const start = async (run: AskedRun): Promise<void> => {
    setStarting(true)
    try {
      on.started(
        await window.prism.orchestration.startRun(portfolioId, run.ids, run.choice, {
          products: run.preview.products,
          pilots: (run.preview.pilots ?? []).map((p) => p.product_id)
        })
      )
    } catch (e) {
      on.failed(e)
    } finally {
      setStarting(false)
    }
  }

  const plan = async (ids: string[], choice: PilotChoice[]): Promise<RunPreview> => {
    const preview = await window.prism.orchestration.previewRun(portfolioId, ids, choice)
    if (preview.error) throw new Error(preview.error)
    return preview
  }

  const ask = async (ids: string[]): Promise<void> => {
    question.current++
    setStarting(true)
    try {
      setAsked({ ids, preview: await plan(ids, []), choice: [], planning: false })
    } catch (e) {
      on.failed(e)
    } finally {
      setStarting(false)
    }
  }

  const choose = async (choice: PilotChoice[]): Promise<void> => {
    if (!asked) return
    const mine = question.current
    setAsked({ ...asked, planning: true, error: undefined })
    let next: AskedRun | null = null
    let failure: unknown
    try {
      next = { ids: asked.ids, preview: await plan(asked.ids, choice), choice, planning: false }
    } catch (e) {
      failure = e
      // What was refused may say that the plan on screen no longer holds either: the choice before it is
      // planned anew, and when that fails too there is nothing left to confirm.
      const preview = await plan(asked.ids, asked.choice).catch(() => null)
      if (preview) next = { ...asked, preview, planning: false, error: text(e) }
    }
    if (question.current !== mine) return
    setAsked(next)
    if (!next) on.failed(failure)
  }

  return {
    blocked: starting ? 'Starting…' : null,
    provider,
    ask,
    asked,
    choose,
    start: () => void (asked && start(asked)),
    close: () => {
      question.current++
      setAsked(null)
    }
  }
}
