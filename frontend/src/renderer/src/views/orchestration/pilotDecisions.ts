/**
 * What you have chosen for a family at the pilots' release, and the decision it comes to. A choice belongs to the
 * pilots as you saw them: once one of them was sent back for revision, the family is chosen anew.
 */
import type { PilotSummary, ReleaseDecision } from '../../../../shared/orchestration'

export type Family = PilotSummary['families'][number]
type Pilot = Family['pilots'][number]

/** `action` null: not decided, the family goes on waiting. */
export interface Choice {
  action: 'release' | 'revise' | 'leave_out' | null
  playbook: string
  /** What should change, per pilot (its task). */
  notes: Record<string, string>
  /** Outdated pilots you do not want brought up to date with the changed knowledge entries, by task. */
  keepOutdated: Record<string, boolean>
}

export const NO_CHOICE: Choice = { action: null, playbook: '', notes: {}, keepOutdated: {} }

/** The family with the revisions of its pilots so far: what a choice is kept under. */
export const choiceKey = (f: Family): string =>
  `${f.family ?? ''}#${f.pilots.reduce((n, t) => n + (t.revise?.revisions.length ?? 0), 0)}`

/** A pilot of the family is with its worker again, sent back by you. */
export const inRevision = (f: Family): boolean => f.pilots.some((t) => t.revise?.open)

export const wasRevised = (f: Family): boolean => f.pilots.some((t) => t.revise?.revisions.length)

/** Goes up when a pilot of these families is sent back and again when it returns: its review is read anew then. */
export const revisionSteps = (families: Family[]): number =>
  families
    .flatMap((f) => f.pilots)
    .reduce((n, t) => n + 2 * (t.revise?.revisions.length ?? 0) - (t.revise?.open ? 1 : 0), 0)

export const canRevise = (t: Pilot): boolean => !!t.revise && t.revise.refused === null

/** Why none of the family's pilots can be sent back, or null when one can. */
export const noRevision = (f: Family): string | null =>
  f.pilots.some(canRevise)
    ? null
    : (f.pilots.map((t) => t.revise?.refused).find(Boolean) ?? 'No pilot of it can be sent back.')

/** The pilots that go back: those with a note, and the outdated ones you did not keep as they are. */
export const sentBack = (f: Family, c: Choice): Array<{ task_id: string; note: string }> =>
  f.pilots
    .filter(canRevise)
    .map((t) => ({ t, note: (c.notes[t.task_id] ?? '').trim() }))
    .filter(({ t, note }) => note || (t.revise?.outdated && !c.keepOutdated[t.task_id]))
    .map(({ t, note }) => ({ task_id: t.task_id, note }))

/** The decision a choice comes to; null while there is none, or nothing says what to revise. */
export function decisionOf(f: Family, c: Choice): ReleaseDecision | null {
  if (c.action === null) return null
  if (c.action === 'revise') {
    const revise = sentBack(f, c)
    return revise.length ? { family: f.family, revise } : null
  }
  return { family: f.family, release: c.action === 'release', playbook: c.playbook.trim() }
}

const count = (n: number, one: string, many: string): string => `${n} ${n === 1 ? one : many}`

/** What the button does with what is chosen. `goesOn`: your decision is all the run waits for. */
export function releaseLabel(decisions: ReleaseDecision[], waiting: number, goesOn: boolean): string {
  const released = decisions.filter((d) => d.release).length
  const pilots = decisions.reduce((n, d) => n + (d.revise?.length ?? 0), 0)
  const parts = [
    ...(released ? [`release ${count(released, 'family', 'families')}`] : []),
    ...(pilots ? [`revise ${count(pilots, 'pilot', 'pilots')}`] : [])
  ]
  if (parts.length) {
    const text = parts.join(', ')
    return `${text[0].toUpperCase()}${text.slice(1)}${goesOn ? ' and go on' : ''}`
  }
  if (!decisions.length) return 'Choose what to release'
  return goesOn && decisions.length === waiting
    ? 'Leave all out and finish'
    : `Leave out ${count(decisions.length, 'family', 'families')}`
}
