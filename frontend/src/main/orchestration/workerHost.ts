/**
 * The host of a batch worker's turn: what `runChatTurn` (ai/chatTurn.ts) gets in place of the chat
 * panel. Nobody is at the window, so the UI round-trip says no; every backend request carries the run's
 * reservation token and its client name; the skills are the run's frozen ones; usage is booked like
 * any chat's and, request by request, into the run's ledger; and the user message is stored by the turn
 * itself, since no panel stores it.
 */
import type { AgentDeps, AgentEvent } from '../ai/agent'
import type { ChatTurnContext } from '../ai/chatTurn'
import type { RunDriver } from '../ai/runHost'
import type { CostSample, UsageLeg } from '../ai/stream'
import type { Skill } from '../ai/systemPrompt'
import type { UnattendedPolicy } from '../ai/unattended'
import type { Transport } from './coreCalls'
import { attempts } from './runRecords'

/** How the batch run names itself in the audit log (the backend's client label pattern). */
export const CLIENT_LABEL = 'PrismLCA batch run'

/** The worker's transport: every request with the reservation token and the client name. */
export const withToken =
  (raw: Transport, token: string): Transport =>
  (method, path, body, headers) =>
    raw(method, path, body, { 'X-Prism-Reservation': token, 'X-Prism-Client': CLIENT_LABEL, ...headers })

/** The run's skills: the live ones, with the fixed rules' frozen copies in place of the same ids. */
export function frozenSkills(
  live: Skill[],
  frozen: Array<{ id: string; name: string; content: string }>
): Skill[] {
  const byId = new Map(frozen.map((s) => [s.id, s]))
  const out = live.map((s) => {
    const f = s.id ? byId.get(s.id) : undefined
    return f ? { ...s, name: f.name, content: f.content } : s
  })
  for (const f of frozen)
    if (!live.some((s) => s.id === f.id))
      out.push({ id: f.id, name: f.name, description: 'A fixed rule of this batch run.', content: f.content })
  return out
}

export interface HostOptions {
  api: Transport
  emit: (ev: AgentEvent) => void
  recordUsage: AgentDeps['recordUsage']
  driver: RunDriver
  turnId: string
  policy: UnattendedPolicy
  skills: Skill[]
  preferredBackground?: string
}

export function headlessContext(o: HostOptions): ChatTurnContext {
  return {
    apiRequest: o.api,
    emit: o.emit,
    callUiTool: async (name) => {
      throw new Error(`${name} needs someone at the PrismLCA window, and nobody is at it during a batch run.`)
    },
    getSkills: async () => o.skills,
    recordUsage: o.recordUsage,
    driver: o.driver,
    turnId: o.turnId,
    interaction: 'unattended',
    policy: o.policy,
    skills: o.skills,
    preferredBackground: o.preferredBackground,
    storeUserMessage: true
  }
}

/** The usage of one attempt: booked into the month like any chat's, and each request into the run's ledger
 *  as it is reported, so the run's spend holds across its workers while they work. */
export interface AttemptUsage {
  record: NonNullable<AgentDeps['recordUsage']>
  /** Resolves once every booking sent so far has an answer; the attempt's end waits for it, so its total
   *  adds only what the ledger does not hold yet. */
  flush: () => Promise<void>
}

export function attemptUsage(o: {
  api: Transport
  attemptId: string
  /** The monthly ledger in Settings (ai/usage.ts). */
  monthly: (modelId: string, u: CostSample) => void
  /** A request's cost, and the run's spend as the backend booked it (null: the booking failed). */
  onBooked: (cost: number, spentNow: number | null) => void
}): AttemptUsage {
  const pending = new Set<Promise<void>>()
  const record = (modelId: string, u: CostSample, leg: UsageLeg): void => {
    o.monthly(modelId, u)
    const cost = Number.isFinite(u.cost) ? Math.max(0, u.cost as number) : 0
    const p: Promise<void> = attempts
      .book(o.api, o.attemptId, {
        ...(u.requestId ? { request_id: u.requestId } : {}),
        leg,
        model: modelId,
        cost_usd: cost,
        prompt: u.prompt ?? 0,
        cached: u.cached ?? 0,
        completion: u.completion ?? 0
      })
      .then(
        (r) => o.onBooked(cost, r.spent_usd),
        // Counted here all the same; the attempt's end books what the ledger missed.
        () => o.onBooked(cost, null)
      )
      .finally(() => pending.delete(p))
    pending.add(p)
  }
  return { record, flush: async () => void (await Promise.all([...pending])) }
}
