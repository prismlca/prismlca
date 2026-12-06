/**
 * One task's life in a batch run, from the queue to its end: provide the model, open (or reopen) its chat,
 * run one attempt as an unattended chat turn, and then — on the attempt's own `finish` — check the model
 * and publish it for review, or send the gate report back to the queue.
 *
 * Every move of the task names the lease the run holds (runRecords.ts), so whatever a stopped or
 * taken-over run still tries to write lands nowhere. A run that is told to stop lets the turn end at the
 * abort and does not start the gates; the task waits as `interrupted` until the run is resumed.
 */
import { randomUUID } from 'node:crypto'

import type { AgentDeps, AgentEvent } from '../ai/agent'
import { runChatTurn, type ChatTurnRequest, type ChatTurnResult } from '../ai/chatTurn'
import { runWithProvider } from '../ai/providers/state'
import type { ProviderId } from '../ai/providers/types'
import type { RunHost } from '../ai/runHost'
import type { Skill } from '../ai/systemPrompt'
import { modelForActive } from '../ipc/shared'
import { getSettings } from '../settings'
import { defaultChatModelFor } from '../../shared/aiDefaults'
import { batchPolicy } from './batchPolicy'
import { allowedSources, auditLines, briefingText, readModelNow } from './briefing'
import { chatMessages, createChat, ownChat, type Transport } from './coreCalls'
import { runGates } from './gates'
import { provision } from './provision'
import { attempts, runs, tasks, type Briefing, type Profile, type TaskRecord } from './runRecords'
import { track } from './runs'
import { frozenSkills, headlessContext } from './workerHost'

/** A product's cost cap when the profile names none. */
export const DEFAULT_CAP_USD = 4
/** Below this, an attempt is not started: the cost guard reads a non-positive limit as "the setting's". */
export const MIN_ATTEMPT_USD = 0.05

export interface TaskEnv {
  /** The run's transport, with its reservation token. */
  api: Transport
  token: string
  host: RunHost
  provider: ProviderId
  emit: (ev: AgentEvent) => void
  recordUsage: AgentDeps['recordUsage']
  liveSkills: () => Promise<Skill[]>
  /** Whether the run has been told to stop (or the mode was switched off). */
  halted: () => boolean
  /** The chat this task drives now, or null when it is done with it. */
  drive: (chatId: string | null, taskId: string) => void
}

/** The product's cap. In this stage every product is built like a pilot: nothing earlier in the batch
 *  has settled anything for it. */
export const capOf = (profile: Profile): number => profile.cost_cap_per_product_usd?.pilot || DEFAULT_CAP_USD

const turnId = (): string => `orc-${randomUUID().replace(/-/g, '').slice(0, 24)}`

/** The worker's chat model: the profile's pilot model, else the chat's, else the provider's default. */
const workerModel = (profile: Profile, provider: ProviderId): string =>
  modelForActive(profile.roles?.pilot) || modelForActive(getSettings().model) || defaultChatModelFor(provider)

/** Settle what a restart left of the previous attempt. True when nothing more is to be done now. */
async function settlePrevious(env: TaskEnv, task: TaskRecord, b: Briefing, db: string): Promise<boolean> {
  const prev = b.previous_attempt
  if (!prev || prev.inherited || prev.state === 'running') return false
  if (prev.finish_status === 'done' && !prev.gate_report) {
    // Stopped while the gates ran: they only read, so they run again on that attempt.
    if (await tasks.move(env.api, task, ['provisioning'], 'gating'))
      await gateAndPublish(env, task, db, b.profile.body, prev.id)
    return true
  }
  if (prev.finish_status === 'deferred') {
    await tasks.move(env.api, task, ['provisioning'], 'finished', {
      result: 'deferred',
      note: String((prev.finish as { summary?: string } | null)?.summary ?? '').slice(0, 2000)
    })
    return true
  }
  if (prev.finish_status === 'waiting') {
    const open = (await tasks.get(env.api, task.id)).decisions.some((d) => d.state === 'open')
    if (open) {
      await tasks.move(env.api, task, ['provisioning'], 'waiting_for_decision')
      return true
    }
  }
  return false
}

async function gateAndPublish(
  env: TaskEnv,
  task: TaskRecord,
  db: string,
  profile: Profile,
  attemptId: string
): Promise<void> {
  const current = (await tasks.binding(env.api, task.id))?.database ?? db
  const report = await runGates({
    api: env.api,
    database: current,
    profile,
    finishStatus: 'done',
    assumptions: await tasks.assumptions(env.api, task.id)
  })
  // Stopped while checking: not a failed gate. The task waits; resumed, the gates run again.
  if (env.halted()) {
    await tasks.move(env.api, task, ['gating'], 'interrupted')
    return
  }
  if (report.passed) await tasks.publish(env.api, task, attemptId, report)
  else await tasks.gateFailed(env.api, task, attemptId, report)
}

/** What the task's work leaves for the run: go on, or stop because the run's budget would be overspent. */
export type TaskOutcome = 'ok' | 'budget'

export async function workTask(env: TaskEnv, task: TaskRecord): Promise<TaskOutcome> {
  const { api } = env
  const b = await tasks.briefing(api, task.id)
  const profile = b.profile.body
  const provided = await provision(api, task, b)
  if ('conflict' in provided) {
    await tasks.move(api, task, ['provisioning'], 'needs_attention', { note: provided.conflict })
    return 'ok'
  }
  const db = provided.database
  let chatId = task.chat_id
  let history = chatId ? await chatMessages(api, db, chatId) : null
  if (!chatId || history === null) {
    chatId = (await createChat(api, db, task.product_name || db)).id
    history = []
  }
  await ownChat(api, env.token, chatId)
  env.drive(chatId, task.id)
  // The window lists the model and its chat from now on, not only after the worker's first edit.
  env.emit({ chatId, type: 'refresh', database: db, graph: false })
  try {
    if (await settlePrevious(env, task, b, db)) return 'ok'
    const left = capOf(profile) - (task.cost_usd || 0)
    if (left <= MIN_ATTEMPT_USD) {
      await tasks.move(api, task, ['provisioning'], 'needs_attention', {
        note: `The product's cost cap of $${capOf(profile).toFixed(2)} is spent.`
      })
      return 'ok'
    }
    // Admission: an attempt starts only when the run's budget still holds its whole cap.
    const budget = profile.budget_usd ?? 0
    if (budget > 0 && (await runs.get(api, task.run_id)).spent_usd + left > budget) {
      await tasks.move(api, task, ['provisioning'], 'queued')
      return 'budget'
    }
    const prev = b.previous_attempt
    const text = briefingText(b, {
      model: db,
      capUsd: left,
      ...(prev ? { modelNow: await readModelNow(api, db), audit: await auditLines(api, prev.turn_id) } : {})
    })
    const skills = frozenSkills(await env.liveSkills(), b.rules.skills)
    // A Stop while the model was provisioned or the briefing read has no turn to abort yet: it is heard
    // here, before an attempt exists, and the task waits for the resume.
    if (env.halted()) {
      await tasks.move(api, task, ['provisioning'], 'interrupted')
      return 'ok'
    }
    const turn = turnId()
    const attempt = await tasks.startAttempt(api, task, turn, chatId)
    const ctx = headlessContext({
      api,
      emit: env.emit,
      recordUsage: env.recordUsage,
      driver: { kind: 'batch-run', id: task.run_id, label: `the batch run “${b.run.title}”` },
      turnId: turn,
      policy: batchPolicy({
        api,
        taskId: task.id,
        attemptId: attempt.id,
        rules: b.rules,
        family: b.family.key,
        knowledge: allowedSources(profile).includes('knowledge base')
      }),
      skills,
      preferredBackground: profile.background?.database || undefined
    })
    const web = profile.web_research === true && getSettings().webSearchEnabled
    // Resolved under the run's provider, not the one Settings has switched to since the run started.
    const roles = await runWithProvider(env.provider, async () => ({
      model: workerModel(profile, env.provider),
      // The profile's review model runs review_model; without one (or one of another provider), Settings'.
      review: modelForActive(profile.roles?.review) || undefined
    }))
    const req: ChatTurnRequest = {
      chatId,
      model: roles.model,
      reviewModel: roles.review,
      activeDb: db,
      history,
      userText: text,
      maxCostUsd: left,
      webSearch: web,
      webSearchAllowed: web
    }
    const chat = chatId
    const out = await env.host.start(
      chat,
      async (controller) => {
        // A Stop between the attempt's record and this start found no turn to abort.
        if (env.halted()) return { ok: false, persisted: false }
        const untrack = track(controller)
        try {
          return await runWithProvider(env.provider, () => runChatTurn(req, controller, ctx))
        } finally {
          untrack()
        }
      },
      (): ChatTurnResult => ({ ok: false, persisted: false })
    )
    const result = out.result
    // A turn that never ran because of a stop ended as a stop would have ended it: it does not count as one
    // of the worker's attempts.
    const outcome = result?.outcome ?? (env.halted() ? 'cancelled' : 'stopped')
    const ended = await attempts.end(api, attempt.id, outcome, result?.cost ?? 0)
    if (env.halted()) {
      // Stopped: a finish the attempt made still stands; without one, the task waits for the resume.
      if (ended.finish_status) {
        const after = await tasks.afterTurn(api, task, attempt.id)
        if (after.state === 'gating') await tasks.move(api, task, ['gating'], 'interrupted')
      } else await tasks.move(api, task, ['running'], 'interrupted')
      return 'ok'
    }
    const after = await tasks.afterTurn(api, task, attempt.id)
    if (after.state === 'gating') await gateAndPublish(env, task, db, profile, attempt.id)
    return 'ok'
  } finally {
    // A stopped run keeps driving the chat until it has given the workspace back (scheduler.ts).
    if (!env.halted()) env.drive(null, task.id)
  }
}
