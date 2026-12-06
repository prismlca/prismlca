/**
 * The host of a batch worker's turn: what `runChatTurn` (ai/chatTurn.ts) gets in place of the chat
 * panel. Nobody is at the window, so the UI round-trip says no; every backend request carries the run's
 * reservation token and its client name; the skills are the run's frozen ones; usage is booked like
 * any chat's; and the user message is stored by the turn itself, since no panel stores it.
 */
import type { AgentDeps, AgentEvent } from '../ai/agent'
import type { ChatTurnContext } from '../ai/chatTurn'
import type { RunDriver } from '../ai/runHost'
import type { Skill } from '../ai/systemPrompt'
import type { UnattendedPolicy } from '../ai/unattended'
import type { Transport } from './coreCalls'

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
