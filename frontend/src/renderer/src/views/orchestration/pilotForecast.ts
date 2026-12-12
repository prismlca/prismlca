/**
 * What the followers of the families you release are expected to cost, and at most: the run's forecast
 * (main/orchestration/forecast.ts) counts every family that waits, and the pilot release narrows it to the
 * families you keep as you choose.
 */
import type { RunForecast } from '../../../../shared/orchestration'
import { usd } from './runApi'

export function releasedForecast(
  forecast: RunForecast,
  released: (family: string | null) => boolean
): { expectedUsd: number | null; worstUsd: number; basis: string } {
  const all = forecast.families.reduce((n, f) => n + f.followers, 0)
  // Every follower has the same cap: the forecast's bound divided by the followers it counts.
  const cap = all ? forecast.worstUsd / all : 0
  const kept = forecast.families.filter((f) => released(f.family))
  // Known when every family you keep has its estimate: one left out without one no longer hides the rest.
  const known = kept.every((f) => f.perFollowerUsd !== null)
  return {
    expectedUsd: known ? kept.reduce((s, f) => s + f.followers * (f.perFollowerUsd ?? 0), 0) : null,
    worstUsd: kept.reduce((n, f) => n + f.followers, 0) * cap,
    basis:
      known && forecast.expectedUsd === null
        ? `From the pilots of the families you release, priced again for the followers' model; each follower at most ${usd(cap)}.`
        : forecast.basis
  }
}
