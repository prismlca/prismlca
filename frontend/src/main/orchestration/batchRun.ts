/**
 * One batch run at work in this process: a pool of workers that take the run's products from its queue,
 * under the workspace reservation the run holds from its first product to its last.
 *
 * Each worker drives the chat of the product in hand (ai/runHost.ts): the chat shows who drives it,
 * refuses what the window would send into it, and offers Stop and Take over — operations on that one
 * product. Stop pauses the product: its turn ends at the abort, it waits as `interrupted`, and the other
 * workers go on. Take over drains it the same way and then hands its model to the person (the reservation
 * lets their writes to that model through), while the other workers go on with theirs.
 *
 * The run's own operations: **Pause** starts no new attempt and lets the ones in flight end with their
 * gates; **Stop now** aborts every turn in hand; **Cancel remaining** cancels what waits and lets the
 * products in hand end. Rules pause the run by themselves: its budget (costs.ts), its provider failing or
 * overloaded again and again, and what its records show (backend orchestration/run_health.py). The run
 * gives the workspace back only after all of its work has settled, so nothing it started can still write.
 */
import { admissionState, onOverload, setLimit, type OverloadEvent } from '../ai/providers/admission'
import { runWithProvider } from '../ai/providers/state'
import type { ProviderId } from '../ai/providers/types'
import { getSettings } from '../settings'
import type { ReleaseDecision, RunLive, WorkerStep } from '../../shared/orchestration'
import { PROVIDER_CAPS } from '../../shared/providerCaps'
import { pilots } from './consistencyRecords'
import { handOver, releaseWorkspace, type Transport } from './coreCalls'
import { LEGS_AT_ONCE, type BudgetBook } from './costs'
import { RunSorter } from './knowledgeSorting'
import { workPlan } from './maintenanceWork'
import { workRecompute } from './recomputeWork'
import { researchPhase } from './referencePhase'
import { runs, tasks, type PauseRule, type TaskRecord } from './runRecords'
import { OFF } from './runs'
import type { SchedulerDeps } from './scheduler'
import { workTask, type TaskEnv, type TaskOutcome } from './taskWork'
import { withToken } from './workerHost'

/** Overload episodes of the run's provider: each takes one worker away, the third within this window
 *  pauses the run. */
const EPISODE_WINDOW_MS = 5 * 60_000
const EPISODES_TO_PAUSE = 3
/** The board is told about changes at most this often. */
const NOTIFY_EVERY_MS = 400
/** A worker waiting for budget looks again after this long, even if no attempt has ended. */
const BUDGET_LOOK_MS = 30_000
/** Task states that are not over: a run with one of them left has not finished. */
const NOT_OVER = ['queued', 'interrupted', 'provisioning', 'running', 'gating', 'publishing']
/** Why a run waits whose workers ended without a reason to halt while products were left. */
const STRANDED = 'The run’s workers ended with products left to build. Resume the run to go on.'
/** A product taken from the queue that is not this worker's to build after all. */
const SKIP = 'skip'

interface Halt {
  rule: PauseRule
  note: string
  /** Stop now: abort the turns in hand. Otherwise only no new attempt starts. */
  now: boolean
}

interface InHand {
  task: TaskRecord
  chatId: string | null
  database: string | null
  step: WorkerStep
  since: number
  cost: number
  /** Stopped on its own: paused in its chat, or taken over. */
  stop: 'pause' | 'take-over' | null
  handOverError: string | null
  /** Resolves when the worker is done with the task — after a take-over, once the model is handed over. */
  done: Promise<void>
  finish: () => void
}

const message = (e: unknown): string => (e instanceof Error ? e.message : String(e))

export class BatchRun {
  private halt: Halt | null = null
  private cancelling = false
  private readonly inHand = new Map<string, InHand>()
  /** The chats this run drives; a product paused on its own keeps its driver until the run ends, so its
   *  chat still offers Take over. */
  private readonly driven = new Set<string>()
  private readonly waiters = new Set<() => void>()
  /** Products the budget sent back to the queue, by task, until a worker takes them again. */
  private readonly budgetWaits = new Map<string, string>()
  private readonly episodes: number[] = []
  private slots: number
  private notifyTimer: NodeJS.Timeout | null = null
  /** Taking from the queue and taking over a waiting product go one at a time: a product is either in a
   *  worker's hand or the person's, never both. */
  private serialQueue: Promise<unknown> = Promise.resolve()
  private readonly api: Transport
  /** Stop now ends the run's own requests too: its research (referencePhase.ts) and its sorting. */
  private readonly ownStop = new AbortController()
  private researching: string[] = []
  /** Which families the entries its workers write concern (knowledgeSorting.ts). */
  private readonly sorter: RunSorter
  private sorting = 0
  done: Promise<void> = Promise.resolve()

  constructor(
    private readonly deps: SchedulerDeps,
    readonly runId: string,
    readonly title: string,
    private readonly token: string,
    /** Bound for the whole run: a switch in Settings while it works changes the next run, not this one. */
    readonly provider: ProviderId,
    readonly workers: number,
    private readonly book: BudgetBook
  ) {
    this.slots = workers
    this.api = withToken(deps.apiRequest, token)
    this.sorter = new RunSorter({
      api: this.api,
      runId,
      provider,
      book,
      signal: this.ownStop.signal,
      taking: this.taking,
      monthly: deps.recordUsage,
      over: () => this.abortAll('budget', book.overNote()),
      onChange: (open) => {
        this.sorting = open
        this.notifySoon()
      }
    })
  }

  // -- the run's operations ---------------------------------------------------------------------------

  /** No new attempt; the ones in flight end with their gates, then the run waits for a resume (`done`). */
  pause(rule: PauseRule = 'user', note = 'Paused by you.'): void {
    this.setHalt({ rule, note, now: false })
  }

  /** Stop every product in hand where it is; resolves once the workspace is free. */
  stopNow(rule: PauseRule = 'user', note = 'Stopped by you.'): Promise<void> {
    this.abortAll(rule, note)
    return this.done
  }

  /** Cancel what waits; the products in hand end their attempt, then the run is over (`done`). Resolves
   *  once what waits is cancelled. */
  async cancelRest(): Promise<void> {
    if (this.cancelling) return
    this.cancelling = true
    this.budgetWaits.clear()
    this.wake()
    this.notifySoon()
    await runs.setState(this.api, this.runId, 'cancelled')
  }

  /**
   * Hand one product's model to the person: its turn stops, the attempt and its gates end, then the task is
   * `taken_over` and the model is theirs. The other workers go on. Resolves once the model is handed over;
   * false when the product is not this run's, a sentence when handing it over failed.
   */
  async takeOver(taskId: string): Promise<boolean | string> {
    const waiting = await this.serial(async () =>
      this.inHand.has(taskId) ? null : this.takeOverWaiting(taskId)
    )
    if (waiting !== null) return waiting
    const h = this.inHand.get(taskId)
    if (!h) return true
    h.stop = 'take-over'
    h.step = 'handing over'
    this.notifySoon()
    if (h.chatId) await this.deps.host.cancel(h.chatId)
    await h.done
    return h.handOverError ?? true
  }

  /** Try a product again that stopped before a worker began on it: queued, and heard by a worker without work. */
  async retry(taskId: string): Promise<void> {
    await tasks.retry(this.api, taskId)
    this.wake()
    this.notifySoon()
  }

  /** Decide on families while the run works: under its own hold on the workspace, and heard by a worker that found
   *  nothing to do. */
  async release(decisions: ReleaseDecision[]): Promise<{ state: string }> {
    const out = await pilots.release(this.api, this.runId, decisions)
    this.wake()
    return out
  }

  /** The product's own Stop (its chat's button): it pauses where it is, the other workers go on. */
  async pauseProduct(taskId: string): Promise<void> {
    const h = this.inHand.get(taskId)
    if (!h) return
    h.stop ??= 'pause'
    h.step = 'stopping'
    this.notifySoon()
    if (h.chatId) await this.deps.host.cancel(h.chatId)
    await h.done
  }

  /** What the board shows of the run beside its records. */
  live(): RunLive {
    return {
      runId: this.runId,
      title: this.title,
      phase: this.halt?.now ? 'stopping' : this.cancelling ? 'cancelling' : this.halt ? 'pausing' : 'working',
      why: this.halt?.note ?? null,
      workers: { started: this.workers, now: this.slots },
      provider: this.provider,
      providerPauseMs: admissionState(this.provider).pausedForMs,
      budget: {
        usd: this.book.budget,
        spent: this.book.spent,
        heldBack: this.book.heldBack(),
        surcharge: this.book.surcharge
      },
      products: [...this.inHand.values()].map((h) => ({
        taskId: h.task.id,
        product: h.task.product_name ?? '',
        chatId: h.chatId,
        database: h.database,
        step: h.step,
        since: h.since,
        costUsd: h.cost
      })),
      waitingForBudget: [...this.budgetWaits.values()],
      researching: this.researching,
      sorting: this.sorting
    }
  }

  // -- the pool -------------------------------------------------------------------------------------------

  async run(): Promise<void> {
    const unsubscribe = onOverload(this.overloaded)
    // Three requests per worker, shared by all of them — the bound the run's budget is held against
    // (costs.ts, LEGS_AT_ONCE). The limit is the provider's, not the run's: until the run ends, every other
    // request of the app to this provider — a chat beside the run included — waits for the same slots.
    setLimit(this.provider, this.workers * LEGS_AT_ONCE)
    try {
      this.sorter.start()
      await this.researchFirst()
      await Promise.all(Array.from({ length: this.workers }, (_, n) => this.worker(n)))
    } finally {
      unsubscribe()
      setLimit(this.provider, null)
      await this.close()
    }
  }

  private taking = (): boolean => !this.halt && !this.cancelling && getSettings().orchestrationEnabled

  /** The literature range of each family the run's pilots build, before they start, where the profile asks for
   *  it (referencePhase.ts). Its failure is the families', never the run's: the pilots start all the same. */
  private async researchFirst(): Promise<void> {
    try {
      const run = await runs.get(this.api, this.runId)
      await runWithProvider(this.provider, () =>
        researchPhase({
          api: this.api,
          run,
          book: this.book,
          signal: this.ownStop.signal,
          taking: this.taking,
          monthly: this.deps.recordUsage,
          over: () => this.abortAll('budget', this.book.overNote()),
          onChange: (now) => {
            this.researching = now
            this.notifySoon()
          }
        })
      )
    } catch {
      // The backend could not plan it: the run goes on without, as a family without a range does.
    } finally {
      this.researching = []
    }
  }

  private async worker(n: number): Promise<void> {
    try {
      // A worker beyond the slots left after an overload ends with the product it has.
      while (n < this.slots && this.taking()) {
        // With nothing in hand the run is about to brief its first products, or to end, and its end counts which
        // models an entry leaves behind (backend knowledge_recheck.py): both want the entries sorted.
        if (!this.inHand.size) {
          await this.sorter.settled()
          if (!this.taking()) break
        }
        const task = await this.serial(() => this.take())
        if (task === SKIP) continue
        if (!task) {
          // Nothing queued now — but a product in another worker's hand can come back to the queue (a check
          // failed, an attempt ended without finish), and that worker may be one an overload retires.
          if (!this.inHand.size) return
          await this.changed()
          continue
        }
        const outcome = await this.work(task)
        if (outcome.kind === 'wait') {
          this.budgetWaits.set(task.id, task.product_name ?? '')
          this.notifySoon()
          await this.changed()
        } else if (outcome.kind === 'budget')
          this.setHalt({ rule: 'budget', note: this.book.fullNote(outcome.capLeft), now: false })
        else if (outcome.kind === 'provider')
          this.setHalt({ rule: 'provider', note: outcome.note, now: false })
        await this.checkHealth()
      }
    } catch (e) {
      // The queue itself failed (the backend refused or is gone): the other workers end their products,
      // and the run waits with the reason.
      this.setHalt({ rule: 'error', note: message(e), now: false })
    }
  }

  /** The run's next product, held by the calling worker (inside `serial`). */
  private async take(): Promise<TaskRecord | null | typeof SKIP> {
    const next = await runs.next(this.api, this.runId)
    if (!next) return null
    // Sent back to the queue by an attempt whose worker is still letting go of it: taken once that worker
    // is done, so a product is never in two hands (its hold on the budget, its chat's driver, Take over).
    const before = this.inHand.get(next.id)
    if (before) {
      await before.done
      // Stopped on its own while it was let go: its own Stop still holds, and a take-over has it already.
      if (before.stop === 'pause') await tasks.move(this.api, next, ['provisioning'], 'interrupted')
      if (before.stop) return SKIP
    }
    this.hold(next)
    return next
  }

  private hold(task: TaskRecord): void {
    this.budgetWaits.delete(task.id)
    let finish = (): void => {}
    const done = new Promise<void>((resolve) => (finish = resolve))
    this.inHand.set(task.id, {
      task,
      chatId: task.chat_id,
      database: task.database,
      step: 'provisioning',
      since: Date.now(),
      cost: 0,
      stop: null,
      handOverError: null,
      done,
      finish
    })
    this.notifySoon()
  }

  private async work(task: TaskRecord): Promise<TaskOutcome> {
    const h = this.inHand.get(task.id)!
    let outcome: TaskOutcome = { kind: 'ok' }
    try {
      // A work order's target whose plan the run carries out itself, step by step, and an outdated model the run
      // gives back to review as it is; every other task is an AI worker's — one that builds a model, or one that
      // changes it for a work order.
      outcome =
        task.strategy === 'apply_plan'
          ? await workPlan(this.env(h), task)
          : task.strategy === 'recompute'
            ? await workRecompute(this.env(h), task)
            : await workTask(this.env(h), task)
      return outcome
    } catch (e) {
      // The task is left where the failure found it; it waits as interrupted, and the run pauses so a
      // person sees why before more is spent.
      const why = message(e)
      await tasks
        .move(this.api, task, ['provisioning', 'running', 'gating', 'publishing'], 'interrupted', {
          note: why.slice(0, 2000)
        })
        .catch(() => undefined)
      this.setHalt({ rule: 'error', note: `A product failed: ${why}`, now: false })
      return outcome
    } finally {
      this.book.release(task.id)
      // A product stopped where it was keeps its driver until the run has given the workspace back (or it
      // is taken over), so nobody types into a chat whose model the run still holds.
      if (h.stop === 'take-over') await this.handOver(h)
      else if (!this.halted(h) && h.chatId) this.undrive(h.chatId)
      // Left waiting after the rest was cancelled: nobody takes it any more.
      if (this.cancelling)
        await tasks
          .move(this.api, task, ['queued', 'interrupted', 'waiting_for_decision'], 'cancelled')
          .catch(() => undefined)
      if (this.inHand.get(task.id) === h) this.inHand.delete(task.id)
      h.finish()
      // A product sent back to wait for budget frees nothing: waking the others would only pass it round.
      if (outcome.kind !== 'wait') this.wake()
      this.notifySoon()
    }
  }

  private env(h: InHand): TaskEnv {
    return {
      api: this.api,
      token: this.token,
      host: this.deps.host,
      provider: this.provider,
      emit: this.deps.emit,
      monthly: this.deps.recordUsage,
      liveSkills: this.deps.getSkills,
      halted: () => this.halted(h),
      mayStart: () => !this.halted(h) && !this.halt && !this.cancelling,
      inHand: (chatId, database) => {
        h.chatId = chatId
        h.database = database
        this.drive(h)
      },
      step: (step) => {
        if (h.stop) return
        h.step = step
        h.since = Date.now()
        this.notifySoon()
      },
      admit: (capLeft) => this.book.admit(h.task.id, capLeft),
      booked: (cost, spentNow) => {
        h.cost += cost
        this.book.booked(h.task.id, cost, spentNow)
        // The hard line: what is spent has reached the budget — every turn in hand stops now.
        if (this.book.over()) this.abortAll('budget', this.book.overNote())
        this.notifySoon()
      },
      settled: (total) => this.book.release(h.task.id, total),
      wroteEntry: () => this.sorter.wrote()
    }
  }

  private halted(h: InHand): boolean {
    return this.halt?.now === true || h.stop !== null || !getSettings().orchestrationEnabled
  }

  // -- halting ----------------------------------------------------------------------------------------------

  /** The first reason to halt stays the one the run gives; Stop now can only make a pause stricter. */
  private setHalt(next: Halt): void {
    if (!this.halt || (next.now && !this.halt.now)) this.halt = next
    this.wake()
    this.notifySoon()
  }

  private abortAll(rule: PauseRule, note: string): void {
    this.setHalt({ rule, note, now: true })
    this.ownStop.abort()
    for (const h of this.inHand.values()) if (h.chatId) void this.deps.host.cancel(h.chatId)
  }

  private overloaded = (ev: OverloadEvent): void => {
    if (ev.provider !== this.provider || this.halt) return
    this.episodes.push(ev.at)
    while (this.episodes.length && ev.at - this.episodes[0] > EPISODE_WINDOW_MS) this.episodes.shift()
    if (this.episodes.length >= EPISODES_TO_PAUSE) {
      const name = PROVIDER_CAPS[this.provider]?.name ?? this.provider
      this.setHalt({
        rule: 'provider',
        note:
          `${name} was overloaded ${EPISODES_TO_PAUSE} times within five minutes (last: ${ev.detail}). ` +
          'The run pauses; resume once the provider answers again.',
        now: false
      })
    } else if (this.slots > 1) {
      this.slots -= 1
      this.notifySoon()
    }
  }

  /** After each product: whether the run's records say it should pause (family red early, the same gate
   *  failing again and again). */
  private async checkHealth(): Promise<void> {
    if (this.halt) return
    const health = await runs.health(this.api, this.runId).catch(() => null)
    if (health?.pause) this.setHalt({ rule: health.pause.rule, note: health.pause.note, now: false })
  }

  // -- handing a product over ------------------------------------------------------------------------------

  private async handOver(h: InHand): Promise<void> {
    try {
      await tasks.takeOver(this.api, h.task.id)
      const db = h.database ?? (await tasks.binding(this.api, h.task.id))?.database ?? null
      if (db) await handOver(this.deps.apiRequest, this.token, db, h.chatId)
    } catch (e) {
      h.handOverError = `The model could not be handed over while the run works: ${message(e)}`
    } finally {
      if (h.chatId) this.undrive(h.chatId)
    }
  }

  /** Take over a product no worker has in hand (waiting, or paused on its own). Null: a worker has it. */
  private async takeOverWaiting(taskId: string): Promise<boolean | string> {
    const task = await tasks.get(this.api, taskId).catch(() => null)
    if (!task || task.run_id !== this.runId) return false
    this.budgetWaits.delete(taskId)
    try {
      await tasks.takeOver(this.api, taskId)
      if (task.database) await handOver(this.deps.apiRequest, this.token, task.database, task.chat_id)
    } catch (e) {
      return `The model could not be handed over while the run works: ${message(e)}`
    } finally {
      if (task.chat_id) this.undrive(task.chat_id)
      this.notifySoon()
    }
    return true
  }

  // -- the chats it drives ------------------------------------------------------------------------------

  private drive(h: InHand): void {
    if (!h.chatId) return
    this.driven.add(h.chatId)
    const taskId = h.task.id
    this.deps.host.setDriver(h.chatId, {
      kind: 'batch-run',
      id: this.runId,
      label: `the batch run “${this.title}”`,
      takeOver: async () => {
        await this.takeOver(taskId)
      },
      stop: () => this.pauseProduct(taskId)
    })
  }

  private undrive(chatId: string): void {
    if (!this.driven.delete(chatId)) return
    this.deps.host.setDriver(chatId, null)
  }

  // -- the end ----------------------------------------------------------------------------------------------

  private async close(): Promise<void> {
    const halt: Omit<Halt, 'now'> | null = !getSettings().orchestrationEnabled
      ? { rule: 'off', note: OFF }
      : this.halt
    if (this.cancelling) {
      // Cancelled again once nothing is in hand: what the products in hand left waiting goes with the rest.
      await runs.setState(this.api, this.runId, 'cancelled').catch(() => undefined)
    } else {
      const record = await runs.get(this.api, this.runId).catch(() => null)
      const left = record?.tasks.some((t) => NOT_OVER.includes(t.state)) ?? true
      // Nothing left to do: the backend closes the run instead of letting it wait. Products left without
      // a reason to halt should not happen; the run then waits with that said, never as still working.
      if (record?.state === 'running' && !left) await runs.next(this.api, this.runId).catch(() => undefined)
      else if (halt || !record || record.state === 'running') {
        const why = halt ?? { rule: 'error' as const, note: STRANDED }
        await runs.setState(this.api, this.runId, 'interrupted', why.note, why.rule).catch(() => undefined)
      }
    }
    await this.sorter.settled()
    await releaseWorkspace(this.deps.apiRequest, this.token).catch(() => undefined)
    for (const chatId of [...this.driven]) this.undrive(chatId)
    if (this.notifyTimer) clearTimeout(this.notifyTimer)
    this.notifyTimer = null
    this.deps.notify(this.runId)
  }

  // -- small machinery --------------------------------------------------------------------------------------

  private serial<T>(fn: () => Promise<T>): Promise<T> {
    const run = this.serialQueue.then(fn, fn)
    this.serialQueue = run.catch(() => undefined)
    return run
  }

  /** Resolves when an attempt has ended or the run halts — or after a while, to look again. */
  private changed(): Promise<void> {
    return new Promise((resolve) => {
      const done = (): void => {
        clearTimeout(timer)
        this.waiters.delete(done)
        resolve()
      }
      const timer = setTimeout(done, BUDGET_LOOK_MS)
      this.waiters.add(done)
    })
  }

  private wake(): void {
    for (const fn of [...this.waiters]) fn()
  }

  private notifySoon(): void {
    if (this.notifyTimer) return
    this.notifyTimer = setTimeout(() => {
      this.notifyTimer = null
      this.deps.notify(this.runId)
    }, NOTIFY_EVERY_MS)
  }
}
