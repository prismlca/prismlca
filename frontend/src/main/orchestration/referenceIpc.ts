/**
 * The window's handle on a portfolio's literature ranges outside a run: what researching chosen families (or every
 * family without a range that fits) would send and cost, said before anything is sent, and the research itself on a
 * click — "Research again" for one family, "Research missing" for all of them. The run's own first phase is
 * referencePhase.ts; both research one family the same way (referenceResearch.ts).
 *
 * Nothing is sent without the click, while the mode is off, while web search is off in Settings, or while a batch
 * run holds the workspace (its first phase researches its own families).
 */
import { ipcMain } from 'electron'

import { getActiveProvider, runWithProvider } from '../ai/providers/state'
import { recordUsage } from '../ai/usage'
import { WORKSPACE_UNKNOWN, activeWorkspace, pinnedTo } from '../ai/workspacePin'
import type { AiIpcDeps } from '../ipc/shared'
import { getSettings } from '../settings'
import type { ResearchPreview } from '../../shared/orchestration'
import { CoreError, call, type Transport } from './coreCalls'
import { RESEARCH_AT_ONCE } from './referencePhase'
import { references } from './referenceRecords'
import { outsideRun, researchFamily, type ResearchOutcome } from './referenceResearch'
import { OFF, onSwitchedOff } from './runs'
import { batchRunning } from './scheduler'

/** What one family's research is expected to cost, low and high — a survey with a dozen web lookups on a
 *  mid-priced model, where the pages the search reads make most of the prompt (a few hundred thousand tokens, in one
 *  request with a provider that searches on its side). Shown as an expectation; the ceiling held back is the
 *  backend's RESEARCH_CAP_USD, which the one request under way can pass. */
export const RESEARCH_ESTIMATE_USD = { low: 0.75, high: 1.5 }

const WEB_OFF = 'Web search is switched off in Settings → AI, so no family can be researched.'
const message = (e: unknown): string => (e instanceof Error ? e.message : String(e))

/** What researching these families would send and cost (``null``: every family without a range that fits). */
export async function researchPreview(
  api: Transport,
  portfolioId: string,
  families: string[] | null,
  redo = false
): Promise<ResearchPreview> {
  const plan = await references.plan(api, portfolioId, families ?? undefined, redo)
  const n = plan.families.filter((f) => !f.why).length
  return {
    families: plan.families,
    estimateUsd: { low: n * RESEARCH_ESTIMATE_USD.low, high: n * RESEARCH_ESTIMATE_USD.high },
    capUsd: plan.research_cap_usd,
    off: getSettings().webSearchEnabled ? null : WEB_OFF
  }
}

export function registerReferenceIpc(deps: AiIpcDeps, changed: (portfolioId: string) => void): void {
  ipcMain.handle(
    'orchestration:references:preview',
    async (
      _e,
      portfolioId: string,
      families: string[] | null,
      redo: boolean
    ): Promise<ResearchPreview | { error: string }> => {
      try {
        return await researchPreview(
          deps.apiRequest,
          portfolioId,
          Array.isArray(families) ? families : null,
          !!redo
        )
      } catch (e) {
        return { error: e instanceof CoreError ? e.message : message(e) }
      }
    }
  )

  ipcMain.handle(
    'orchestration:references:research',
    async (
      _e,
      portfolioId: string,
      families: string[] | null,
      redo: boolean
    ): Promise<{ outcomes: ResearchOutcome[] } | { error: string }> => {
      if (!getSettings().orchestrationEnabled) return { error: OFF }
      if (!getSettings().webSearchEnabled) return { error: WEB_OFF }
      if (batchRunning())
        return {
          error:
            'A batch run works in this workspace: its first phase researches its own families. Wait for it.'
        }
      // Marked from here on, so a run asked to start meanwhile waits for it (scheduler.ts). Switching the mode off
      // stops what works and starts nothing more, as it stops a run — from before the first await on.
      const stop = new AbortController()
      const unsubscribe = onSwitchedOff(() => stop.abort())
      const goOn = (): boolean =>
        !stop.signal.aborted && getSettings().orchestrationEnabled && getSettings().webSearchEnabled
      return outsideRun(async () => {
        try {
          // Every request names the workspace the research starts in: after a switch the backend refuses its
          // writes instead of filing them in a portfolio of the same id there (a restored backup carries ids),
          // and no further family starts. The one under way loses its answer; returning to the workspace fails
          // its row (runs.sweep_after_restart), as it does a chat turn's.
          const home = await activeWorkspace(deps.apiRequest)
          if (!home) return { error: WORKSPACE_UNKNOWN }
          const api = pinnedTo(home, deps.apiRequest)
          const atHome = async (): Promise<boolean> => (await activeWorkspace(deps.apiRequest)) === home
          const plan = await references.plan(
            api,
            portfolioId,
            Array.isArray(families) ? families : undefined,
            !!redo
          )
          const queue = plan.families.filter((f) => !f.why).map((f) => f.family)
          const profile = await call<{ body?: { roles?: { research?: string } } }>(
            api,
            'GET',
            `/api/v1/orchestration/portfolios/${encodeURIComponent(portfolioId)}/profile`
          )
          const provider = getActiveProvider()
          const model = profile.body?.roles?.research ?? ''
          const outcomes: ResearchOutcome[] = []
          const next = async (): Promise<string | undefined> =>
            goOn() && (await atHome()) ? queue.shift() : undefined
          const lane = async (): Promise<void> => {
            for (let family = await next(); family !== undefined; family = await next()) {
              outcomes.push(
                await researchFamily({
                  api,
                  portfolioId,
                  family,
                  runId: null,
                  model,
                  capUsd: plan.research_cap_usd,
                  signal: stop.signal,
                  monthly: (m, u) => recordUsage(m, u)
                })
              )
              changed(portfolioId)
            }
          }
          await runWithProvider(provider, () =>
            Promise.all(Array.from({ length: RESEARCH_AT_ONCE }, lane)).then(() => undefined)
          )
          return { outcomes }
        } catch (e) {
          return { error: e instanceof CoreError ? e.message : message(e) }
        } finally {
          unsubscribe()
        }
      })
    }
  )
}
