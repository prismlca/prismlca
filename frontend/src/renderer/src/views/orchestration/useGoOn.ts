/**
 * Before a waiting run goes on — Resume, or the release of its pilots — the run is read again, and when the
 * profile or the fixed rules it builds against changed since it started (backend runs.py `moved_on`), a person
 * is asked first. The run goes on with what held at its start, so every model it publishes from then on is
 * outdated: paid for, and to be done again. The way out is offered first: cancel what the run has left and, for
 * a run that builds models, build those products in a new run against the profile as it is now — its own
 * confirmation says what that may cost. A change that only steers runs (the budget, the caps) is no such change.
 */
import { useState } from 'react'

import type { ConfirmSpec } from '../ConfirmDialog'
import { runApi, type RunDetail } from './runApi'

type Outcome = { error?: string }
type Act = (fn: () => Promise<Outcome>) => Promise<void>

/** "the profile (system boundary) and the fixed rules (R1 added)" */
function changed(moved: string[]): string {
  const parts = moved.map((m) => `the ${m}`)
  return parts.length > 1 ? `${parts.slice(0, -1).join(', ')} and ${parts[parts.length - 1]}` : parts[0]
}

/** What the run would go on with, for the title. */
function old(moved: string[]): string {
  const rules = moved.filter((m) => m.startsWith('fixed rules')).length
  return !rules ? 'profile' : rules === moved.length ? 'rules' : 'profile and rules'
}

/** The question before the run goes on, or null when nothing it builds against moved on. `release`: the run goes
 *  on by the release of its pilots, not by Resume. */
export function goOnQuestion(
  run: RunDetail,
  release: boolean,
  how: { goOn: () => void; anew: () => void }
): ConfirmSpec | null {
  const moved = run.moved_on ?? []
  if (!moved.length) return null
  const builds = run.kind !== 'maintenance'
  const instead = builds
    ? 'Instead, cancel what it has left and build those products in a new run, against the profile and rules as ' +
      'they are now; before it starts, it says what it may cost.' +
      (release ? ' Its pilots are built anew too, and playbooks written here are not kept.' : '')
    : 'Instead, cancel what it has left: a new work order over those products works against the profile and ' +
      'rules as they are now.'
  return {
    title: `${release ? 'Release' : 'Resume'} on the old ${old(moved)}?`,
    message:
      `Since this run started, ${changed(moved)} changed. The run goes on with what held at its start, so every ` +
      `model it ${builds ? 'builds' : 'changes'} from now on would be published as Outdated: paid for, and to be ` +
      `done again. ${instead}`,
    confirmLabel: builds ? 'Cancel and build anew' : 'Cancel remaining',
    secondary: { label: release ? 'Release anyway' : 'Resume anyway', onClick: how.goOn },
    onConfirm: how.anew
  }
}

export interface GoOn {
  /** Let the run go on by `go` — after asking, when what it builds against moved on since it started. */
  ask: (run: RunDetail, go: () => Promise<Outcome>, release?: boolean) => Promise<void>
  confirm: ConfirmSpec | null
  close: () => void
}

/**
 * @param act runs an operation of the run and reads it again (useRunBoard)
 * @param newRun asks for a new run over these products (useBuildRun's confirmation)
 */
export function useGoOn(act: Act, newRun: (productIds: string[]) => void): GoOn {
  const [confirm, setConfirm] = useState<ConfirmSpec | null>(null)

  const anew = (run: RunDetail): Promise<void> =>
    act(async () => {
      const orch = window.prism.orchestration
      if (run.kind === 'maintenance') return orch.cancelRun(run.id)
      const left = await orch.cancelForNewRun(run.id)
      if (left.error) return left
      if (left.productIds?.length) newRun(left.productIds)
      return {}
    })

  const ask = async (run: RunDetail, go: () => Promise<Outcome>, release = false): Promise<void> => {
    // Read again at the click: the profile may have changed on its own tab since the board last read the run.
    // A run that cannot be read again does not go on: what the board read last may be from before the change.
    let now: RunDetail
    try {
      now = await runApi.get(run.id)
    } catch (e) {
      const why = e instanceof Error ? e.message : String(e)
      return act(async () => ({ error: `The run could not be read again, so it did not go on: ${why}` }))
    }
    const question = goOnQuestion(now, release, { goOn: () => void act(go), anew: () => void anew(now) })
    if (question) setConfirm(question)
    else await act(go)
  }

  return { ask, confirm, close: () => setConfirm(null) }
}
