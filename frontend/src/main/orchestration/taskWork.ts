/**
 * One task's life in a batch run, from the queue to its end: provide the model, open (or reopen) its chat,
 * run one attempt as an unattended chat turn, and then — on the attempt's own `finish` — check the model
 * and publish it for review, or send the gate report back to the queue.
 *
 * Every move of the task names the lease the run holds (runRecords.ts), so whatever a stopped or
 * taken-over run still tries to write lands nowhere. Two ways to halt reach it from the run (batchRun.ts):
 * stopped now (the run's Stop now, the product's own Stop or Take over, the mode switched off) aborts the
 * turn and starts no gate — the task waits as `interrupted`; a pause only keeps the next attempt from
 * starting, and the attempt in flight ends with its gates.
 *
 * An attempt starts only when the run's budget holds it beside what the other workers hold back
 * (costs.ts); otherwise the task goes back to the queue and the worker waits, or the run pauses.
 */
import { randomUUID } from 'node:crypto'

import type { AgentEvent } from '../ai/agent'
import { runChatTurn, type ChatTurnRequest, type ChatTurnResult } from '../ai/chatTurn'
import { findModel } from '../ai/models'
import { runWithProvider } from '../ai/providers/state'
import type { ProviderId } from '../ai/providers/types'
import type { RunHost } from '../ai/runHost'
import type { CostSample } from '../ai/stream'
import type { Skill } from '../ai/systemPrompt'
import { modelForActive } from '../ipc/shared'
import { getSettings } from '../settings'
import { defaultChatModelFor } from '../../shared/aiDefaults'
import type { WorkerStep } from '../../shared/orchestration'
import { batchPolicy } from './batchPolicy'
import { keepingBlocks } from './blockGuard'
import { precedents } from './consistencyRecords'
import { allowedSources, auditLines, briefingText, readModelNow } from './briefing'
import { chatMessages, createChat, modelBrief, ownChat, type Transport } from './coreCalls'
import { DEFAULT_CAP_USD, MIN_ATTEMPT_USD, usd, type Admission } from './costs'
import { CopiedConcerns } from './copiedConcerns'
import { discarder } from './discardCopy'
import { reportWrongFamily } from './wrongFamily'
import { runGates } from './gates'
import { maintenance } from './maintenanceRecords'
import { KnowledgeShown, type ShownEntry } from './knowledgeShown'
import { collectSignals, type Measured } from './reviewSignals'
import { workerPhoto } from './photos/workerPhoto'
import { copiedInProgress } from './precedentBriefing'
import { provision } from './provision'
import { providerFault } from './providerFault'
import { attempts, tasks, type Briefing, type Profile, type TaskRecord } from './runRecords'
import { track } from './runs'
import { attemptUsage, frozenSkills, headlessContext } from './workerHost'

export interface TaskEnv {
  /** The run's transport, with its reservation token. */
  api: Transport
  token: string
  host: RunHost
  provider: ProviderId
  emit: (ev: AgentEvent) => void
  /** The month's usage ledger (ai/usage.ts); the run's own ledger is booked here. */
  monthly: (modelId: string, u: CostSample) => void
  liveSkills: () => Promise<Skill[]>
  /** Stopped now: the turn is aborted, no gate starts, the task waits as `interrupted`. */
  halted: () => boolean
  /** Whether a new attempt may start — not when halted, nor while the run pauses. */
  mayStart: () => boolean
  /** The model and chat the task works in, once both are known: the run drives the chat from here on (a
   *  work order's plan carried out without an AI worker has no chat). */
  inHand: (chatId: string | null, database: string) => void
  /** Where the task stands, for the run's board. */
  step: (step: WorkerStep) => void
  /** Hold back in the run's budget what the attempt may spend (costs.ts `BudgetBook.admit`). */
  admit: (capLeft: number) => Admission
  /** A request of the attempt was booked: its cost, and the run's spend as the backend has it. */
  booked: (cost: number, spentNow: number | null) => void
  /** The attempt is over at this total (its own count): nothing is held back for it any more. */
  settled: (totalUsd: number) => void
  /** The worker wrote or corrected a knowledge entry. */
  wroteEntry?: () => void
}

/** The product's cap: a pilot's, or a follower's — one that starts from what its family's pilots settled,
 *  so the profile gives it less (a follower without a cap of its own gets a pilot's). */
export const capOf = (profile: Profile, role?: string | null): number => {
  const caps = profile.cost_cap_per_product_usd
  return (role === 'follower' ? caps?.follower || caps?.pilot : caps?.pilot) || DEFAULT_CAP_USD
}

const turnId = (): string => `orc-${randomUUID().replace(/-/g, '').slice(0, 24)}`

/** The worker's chat model: the profile's model for its role (a follower without one takes the pilots'),
 *  else the chat's, else the provider's default. */
export const workerModel = (profile: Profile, provider: ProviderId, role?: string | null): string =>
  (role === 'follower' ? modelForActive(profile.roles?.follower) : '') ||
  modelForActive(profile.roles?.pilot) ||
  modelForActive(getSettings().model) ||
  defaultChatModelFor(provider)

/** Settle what a restart left of the previous attempt. True when nothing more is to be done now. */
async function settlePrevious(env: TaskEnv, task: TaskRecord, b: Briefing, db: string): Promise<boolean> {
  const prev = b.previous_attempt
  if (!prev || prev.inherited || prev.state === 'running') return false
  // Sent back for revision after that attempt: what it left is what the person saw, and the work goes on from it.
  if (b.revision && prev.n <= b.revision.after) return false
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

/** `shown`: what the attempt read of the knowledge base, recorded with the model; none for an attempt a restart
 *  left finished, whose reading is gone with the process (knowledgeShown.ts). */
async function gateAndPublish(
  env: TaskEnv,
  task: TaskRecord,
  db: string,
  profile: Profile,
  attemptId: string,
  shown: ShownEntry[] = []
): Promise<void> {
  const current = (await tasks.binding(env.api, task.id))?.database ?? db
  const assumptions = await tasks.assumptions(env.api, task.id)
  const measured: Measured = {}
  const report = await runGates({
    api: env.api,
    database: current,
    profile,
    finishStatus: 'done',
    assumptions,
    measured,
    workOrder: task.strategy === 'agent'
  })
  // Stopped while checking: not a failed gate. The task waits; resumed, the gates run again.
  if (env.halted()) {
    await tasks.move(env.api, task, ['gating'], 'interrupted')
    return
  }
  if (report.passed) {
    env.step('publishing')
    const lead = measured.results?.[0]?.method ?? profile.methods?.[0] ?? null
    const signals = await collectSignals(env.api, current, measured, lead, assumptions)
    await tasks.publish(env.api, task, attemptId, report, signals, shown)
  } else await tasks.gateFailed(env.api, task, attemptId, report)
}

/**
 * What the task's work leaves for the run: go on; wait until another worker's attempt has ended (the
 * budget holds this one only then, and the task is queued again); pause, because the budget holds no
 * further attempt at all or the provider failed it — with the reason.
 */
export type TaskOutcome =
  | { kind: 'ok' }
  | { kind: 'wait' }
  | { kind: 'budget'; capLeft: number }
  | { kind: 'provider'; note: string }

const OK: TaskOutcome = { kind: 'ok' }

export async function workTask(env: TaskEnv, task: TaskRecord): Promise<TaskOutcome> {
  const { api } = env
  env.step('provisioning')
  // How the model starts is decided once, before the first briefing (a copy of a released model, or new).
  await precedents.start(api, task.id)
  const b = await tasks.briefing(api, task.id)
  const profile = b.profile.body
  const cap = capOf(profile, b.role)
  const provided = await provision(api, task, b)
  if ('conflict' in provided) {
    await tasks.move(api, task, ['provisioning'], 'needs_attention', { note: provided.conflict })
    return OK
  }
  const db = provided.database
  // Changing a model for a work order: backed up, and its binding incomplete, before the first attempt writes.
  if (task.strategy === 'agent') await maintenance.begin(api, task)
  let chatId = task.chat_id
  let history = chatId ? await chatMessages(api, db, chatId) : null
  if (!chatId || history === null) {
    chatId = (await createChat(api, db, task.product_name || db)).id
    history = []
  }
  await ownChat(api, env.token, chatId)
  env.inHand(chatId, db)
  // The window lists the model and its chat from now on, not only after the worker's first edit.
  env.emit({ chatId, type: 'refresh', database: db, graph: false })
  if (await settlePrevious(env, task, b, db)) return OK
  // A pilot sent back for revision has its cap anew: what it cost before was spent on what the person saw.
  const left = cap - Math.max(0, (task.cost_usd || 0) - (b.revision?.spent ?? 0))
  if (left <= MIN_ATTEMPT_USD) {
    await tasks.move(api, task, ['provisioning'], 'needs_attention', {
      note: `The product's cost cap of ${usd(cap)} is spent.`
    })
    return OK
  }
  // A pause or stop while the model was provisioned has no turn to abort yet: heard here, before
  // anything is held back, and the task waits for the resume.
  if (!env.mayStart()) {
    await tasks.move(api, task, ['provisioning'], 'interrupted')
    return OK
  }
  const admitted = env.admit(left)
  if (admitted !== 'ok') {
    env.step('waiting for budget')
    await tasks.move(api, task, ['provisioning'], 'queued')
    return admitted === 'wait' ? { kind: 'wait' } : { kind: 'budget', capLeft: left }
  }
  let total = 0
  try {
    const prev = b.previous_attempt
    const learnFrom = b.start?.strategy === 'new' ? b.start.precedent : undefined
    const text = briefingText(b, {
      model: db,
      capUsd: left,
      ...(learnFrom && !prev
        ? { precedentBrief: await modelBrief(api, learnFrom.database).catch(() => '') }
        : {}),
      ...(prev || b.work_order || b.outdated || b.revision ? { modelNow: await readModelNow(api, db) } : {}),
      ...(prev ? { audit: await auditLines(api, prev.turn_id) } : {})
    })
    const skills = frozenSkills(await env.liveSkills(), b.rules.skills)
    // Heard again after the briefing was read: still before an attempt exists.
    if (!env.mayStart()) {
      await tasks.move(api, task, ['provisioning'], 'interrupted')
      return OK
    }
    const turn = turnId()
    const attempt = await tasks.startAttempt(api, task, turn, chatId)
    // The briefing shows the family's entries only where the profile lets workers use the knowledge base.
    const knowledgeOn = allowedSources(profile).includes('knowledge base')
    const shown = new KnowledgeShown(knowledgeOn ? b.knowledge : [])
    // A knowledge re-check hands its entries in the briefing: they are read, and each is answered in the finish.
    const recheck = b.work_order?.origin === 'knowledge' ? (b.work_order.knowledge ?? []) : null
    if (recheck) shown.briefed(recheck)
    // So are the changed entries of a pilot sent back, whose worker may still correct them.
    // A work order's worker is handed them too, and may answer them.
    const changed = b.revision?.entries ?? b.work_order?.changed_entries ?? []
    if (knowledgeOn) shown.briefed(changed)
    const copied = b.copied_concerns?.length ? new CopiedConcerns(b.copied_concerns) : undefined
    const usage = attemptUsage({ api, attemptId: attempt.id, monthly: env.monthly, onBooked: env.booked })
    // Resolved under the run's provider, not the one Settings has switched to since the run started.
    const roles = await runWithProvider(env.provider, async () => ({
      model: workerModel(profile, env.provider, b.role),
      // The profile's review model runs review_model; without one (or one of another provider), Settings'.
      review: modelForActive(profile.roles?.review) || undefined
    }))
    const copy = copiedInProgress(b)
    const photo = await workerPhoto(api, b.product, copy?.product_id)
    const seesPhoto = !!photo && findModel(roles.model, env.provider).vision
    // What a person asks for in an order of their own; one the program wrote names no value of a photo.
    const order = b.work_order?.origin === 'user' ? b.work_order.intent || b.work_order.title : undefined
    const ctx = headlessContext({
      // The turn's tools write through this one: a rewritten comment keeps its assumption blocks.
      api: keepingBlocks(api, task.id),
      emit: env.emit,
      recordUsage: usage.record,
      driver: { kind: 'batch-run', id: task.run_id, label: `the batch run “${b.run.title}”` },
      turnId: turn,
      policy: batchPolicy(
        {
          api,
          taskId: task.id,
          attemptId: attempt.id,
          rules: b.rules,
          family: b.family.key,
          knowledge: knowledgeOn,
          sharePrecedents: profile.share_precedents !== false,
          shown,
          recheck: recheck?.map((k) => ({ id: String(k.id), version: Number(k.version) })),
          answersEntries: changed.length > 0,
          wroteEntry: env.wroteEntry,
          copiedConcerns: copied,
          ...(copy
            ? {
                discardCopy: discarder({
                  api,
                  taskId: task.id,
                  attemptId: attempt.id,
                  turn,
                  profile,
                  start: b.start!,
                  onEmptied: (database) => {
                    copied?.lift()
                    env.emit({ chatId, type: 'refresh', database, graph: true })
                  }
                })
              }
            : {}),
          ...(b.family_check
            ? {
                wrongFamily: (family: string, reason: string) =>
                  reportWrongFamily({ api, taskId: task.id, attemptId: attempt.id, turn }, family, reason)
              }
            : {})
        },
        b.work_order ? null : profile,
        b.role !== 'follower',
        b.built_under,
        seesPhoto ? { product: b.product, order } : undefined
      ),
      skills,
      preferredBackground: profile.background?.database || undefined
    })
    const web = profile.web_research === true && getSettings().webSearchEnabled
    const req: ChatTurnRequest = {
      chatId,
      model: roles.model,
      reviewModel: roles.review,
      activeDb: db,
      history,
      userText: text,
      photo: photo && { ...photo, ordered: !!order },
      maxCostUsd: left,
      webSearch: web,
      webSearchAllowed: web,
      // The profile's background is the only one released to the worker: its searches stay in it, as the
      // binding method settings say, instead of reaching every background installed.
      backgroundDbs: profile.background?.database ? [profile.background.database] : undefined
    }
    const chat = chatId
    env.step('working')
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
    const fault = providerFault(result)
    // A turn that never ran because of a stop ended as a stop would have ended it, and one the provider
    // cut off was not the worker's doing: neither counts as one of the worker's attempts.
    const outcome = fault ? 'provider' : (result?.outcome ?? (env.halted() ? 'cancelled' : 'stopped'))
    total = result?.cost ?? 0
    await usage.flush()
    const ended = await attempts.end(api, attempt.id, outcome, total)
    env.settled(total)
    if (env.halted()) {
      // Stopped: a finish the attempt made still stands; without one, the task waits for the resume.
      if (ended.finish_status) {
        const after = await tasks.afterTurn(api, task, attempt.id)
        if (after.state === 'gating') await tasks.move(api, task, ['gating'], 'interrupted')
      } else await tasks.move(api, task, ['running'], 'interrupted')
      return OK
    }
    const after = await tasks.afterTurn(api, task, attempt.id)
    if (after.state === 'gating') {
      env.step('checking')
      await gateAndPublish(env, task, db, profile, attempt.id, shown.atFinish())
    }
    if (fault && !ended.finish_status)
      return {
        kind: 'provider',
        note: `The provider failed a product’s turn: ${(result?.error ?? 'no answer').slice(0, 300)}`
      }
    return OK
  } finally {
    // Whatever ended the attempt, nothing is held back for it any more.
    env.settled(total)
  }
}
