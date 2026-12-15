/**
 * The profile check's two calls from the window: what one check would cost, said on the button, and the
 * check itself (profileCheck.ts) — one request to the review model, only on a click. Like the mode's
 * other model calls, neither sends anything while the mode is switched off.
 */
import { ipcMain } from 'electron'

import { reviewerModel } from '../ai/critic'
import { WORKSPACE_UNKNOWN, activeWorkspace, pinnedTo } from '../ai/workspacePin'
import { recordUsage } from '../ai/usage'
import { modelForActive, type AiIpcDeps } from '../ipc/shared'
import { getSettings } from '../settings'
import type { ProfileCheckEstimate, ProfileCheckResult } from '../../shared/orchestration'
import { costOf, modelLabel, priceOf } from './pricing'
import { checkProfile, estimateCheckTokens, profileCheckMessage } from './profileCheck'
import type { Briefing, Profile } from './runRecords'
import { OFF, track } from './runs'

interface Settings {
  workspace: string
  rev: number
  rulesRev: number
  profile: Profile
  rules: Briefing['rules']['rules']
}

const base = (portfolioId: string): string =>
  `/api/v1/orchestration/portfolios/${encodeURIComponent(portfolioId)}`

/**
 * The portfolio's current profile and its own fixed rules, or the sentence that says why not. Both or
 * nothing: a check that read the profile without the rules would call settings fitting that are not. And
 * both from one workspace: a portfolio keeps its id in a restored copy, so the reads name the workspace
 * that was active when they began, and a switch in between ends them instead of mixing the two.
 */
async function loadSettings(deps: AiIpcDeps, portfolioId: string): Promise<Settings | string> {
  const workspace = await activeWorkspace(deps.apiRequest)
  if (!workspace) return WORKSPACE_UNKNOWN
  const api = pinnedTo(workspace, deps.apiRequest)
  const profile = await api('GET', `${base(portfolioId)}/profile`)
  if (profile.status >= 400) return `Could not read the profile (HTTP ${profile.status}).`
  const p = profile.body as { rev?: number; body?: Profile } | null
  const rules = await api('GET', `${base(portfolioId)}/rules`)
  const r = rules.body as { rev?: number; rules?: Briefing['rules']['rules'] } | null
  if (rules.status >= 400 || !Array.isArray(r?.rules))
    return `Could not read the fixed rules (HTTP ${rules.status}).`
  return { workspace, rev: p?.rev ?? 0, rulesRev: r.rev ?? 0, profile: p?.body ?? {}, rules: r.rules }
}

/** The model that checks — the one a run's reviews go to: the profile's review model, else the one
 *  chosen in Settings, else the provider's default. A choice made under another provider reads as not set. */
const checkModel = (profile: Profile): string =>
  reviewerModel(
    modelForActive(modelForActive(profile.roles?.review) || getSettings().reviewModel) || undefined
  )

export function registerProfileCheckIpc(deps: AiIpcDeps): void {
  /** What one check would cost — shown on the button before anyone clicks it. */
  ipcMain.handle(
    'orchestration:profile-check:estimate',
    async (_e, portfolioId: string): Promise<ProfileCheckEstimate> => {
      const empty = { workspace: '', model: '', modelLabel: '', usd: null, rev: 0, rulesRev: 0 }
      if (!getSettings().orchestrationEnabled) return { ...empty, error: OFF }
      const settings = await loadSettings(deps, portfolioId)
      if (typeof settings === 'string') return { ...empty, error: settings }
      // Switched off while the profile was read: no price is asked for either.
      if (!getSettings().orchestrationEnabled) return { ...empty, error: OFF }
      const model = checkModel(settings.profile)
      const price = await priceOf(model)
      const tokens = estimateCheckTokens(profileCheckMessage(settings.profile, settings.rules))
      return {
        workspace: settings.workspace,
        rev: settings.rev,
        rulesRev: settings.rulesRev,
        model,
        modelLabel: modelLabel(model),
        usd: price ? costOf(tokens, price) : null
      }
    }
  )

  /** Ask the review model where the profile's settings do not fit together. */
  ipcMain.handle(
    'orchestration:profile-check',
    async (_e, portfolioId: string): Promise<ProfileCheckResult> => {
      const none = { workspace: '', rev: 0, rulesRev: 0, points: [], modelLabel: '' }
      if (!getSettings().orchestrationEnabled) return { ...none, error: OFF }
      const controller = new AbortController()
      const untrack = track(controller)
      try {
        const settings = await loadSettings(deps, portfolioId)
        if (typeof settings === 'string') return { ...none, error: settings }
        // Switched off while the profile was read: nothing goes out.
        if (controller.signal.aborted || !getSettings().orchestrationEnabled) return { ...none, error: OFF }
        const model = checkModel(settings.profile)
        const points = await checkProfile(settings.profile, settings.rules, {
          model,
          signal: controller.signal,
          onCost: (id, sample) => recordUsage(id, sample, 'modelling')
        })
        // Switched off while the model wrote: what had arrived is not an answer.
        if (controller.signal.aborted) return { ...none, error: OFF }
        const answered = {
          workspace: settings.workspace,
          rev: settings.rev,
          rulesRev: settings.rulesRev,
          modelLabel: modelLabel(model)
        }
        return points
          ? { ...answered, points }
          : { ...answered, points: [], error: 'The model did not answer in the form asked for. Check again.' }
      } catch (e) {
        if (controller.signal.reason === OFF) return { ...none, error: OFF }
        return { ...none, error: e instanceof Error ? e.message : String(e) }
      } finally {
        untrack()
      }
    }
  )
}
