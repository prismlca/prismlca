/**
 * Build models for the checked products: first what the run would hold back and how far over its budget
 * it can end at most (asked of the main process, said in a confirmation), then — on Build models — the
 * run itself, started in the main process.
 */
import { useState } from 'react'

import type { RunStart } from '../../../../shared/orchestration'
import { PROVIDER_CAPS } from '../../../../shared/providerCaps'
import { useAppSettings } from '../../lib/appSettings'
import type { ConfirmSpec } from '../ConfirmDialog'
import { previewText } from './runPreview'

export interface BuildRun {
  /** Why Build models cannot be clicked now, or null. */
  blocked: string | null
  /** Ask for the confirmation of a run over these products. */
  ask: (productIds: string[]) => Promise<void>
  confirm: ConfirmSpec | null
  closeConfirm: () => void
}

export function useBuildRun(
  portfolioId: string,
  on: { started: (out: RunStart) => void; failed: (e: unknown) => void }
): BuildRun {
  // The provider the run will use: the one Settings names when it starts (main/orchestration/scheduler.ts).
  const provider = PROVIDER_CAPS[useAppSettings().provider ?? 'openrouter']?.name
  const [starting, setStarting] = useState(false)
  const [confirm, setConfirm] = useState<ConfirmSpec | null>(null)

  const start = async (ids: string[]): Promise<void> => {
    setStarting(true)
    try {
      on.started(await window.prism.orchestration.startRun(portfolioId, ids))
    } catch (e) {
      on.failed(e)
    } finally {
      setStarting(false)
    }
  }

  const ask = async (ids: string[]): Promise<void> => {
    setStarting(true)
    try {
      const preview = await window.prism.orchestration.previewRun(portfolioId, ids)
      if (preview.error) throw new Error(preview.error)
      setConfirm({
        title: ids.length === 1 ? 'Build a model for 1 product?' : `Build models for ${ids.length} products?`,
        message: previewText(preview, provider),
        confirmLabel: 'Build models',
        onConfirm: () => void start(ids)
      })
    } catch (e) {
      on.failed(e)
    } finally {
      setStarting(false)
    }
  }

  return { blocked: starting ? 'Starting…' : null, ask, confirm, closeConfirm: () => setConfirm(null) }
}
