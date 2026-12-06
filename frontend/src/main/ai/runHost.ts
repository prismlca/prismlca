/**
 * The assistant runs of this process and their order per chat — whoever starts them: the chat panel
 * (ipc/chat.ts) or a caller that drives a chat without anyone at the window.
 *
 * It owns what both kinds of caller must agree on, so neither keeps a copy:
 *
 * - the **controllers** (`RunControllers`, shared with the report writer): Stop aborts them, `ai:isRunning`
 *   and the keep-awake rule (activeWork.ts) read them;
 * - the **end of each run** per chat (`finals`): a superseding run and a Stop wait for the old run to have
 *   written its record, transcript and answer — one writer per chat, in order;
 * - the **driver** of a chat's run, when something other than the chat panel started it: the chat shows
 *   who drives it and offers "Take over", which is the driver's operation, not a Stop.
 */
import type { RunControllers } from '../ipc/shared'
import type { RunDriverRecord } from '../../shared/plan'

/**
 * Who drives a chat, as the chat shows it ("Driven by {label}"). Generic: the host knows nothing about
 * any driver. It drives the chat for as long as it holds it — across its runs and the work between them.
 */
export type RunDriver = RunDriverRecord

/** A driver as the host keeps it: with its two operations on the chat. */
export interface DriverHandle extends RunDriver {
  /** Stop driving this chat and let its work settle; resolves once a person may work in it. */
  takeOver: () => Promise<void>
  /** The chat's Stop button: halt the driver's work (it may be resumed later). */
  stop: () => Promise<void>
}

/** The answer to a message typed into a chat that something else drives. */
export const drivenRefusal = (d: RunDriver): string =>
  `This chat is driven by ${d.label}. Take over to write in it.`

export class RunHost {
  private readonly finals = new Map<string, Promise<unknown>>()
  private readonly drivers = new Map<string, DriverHandle>()

  constructor(
    readonly controllers: RunControllers,
    /** Told whenever a chat's driver changes, so the window can show or drop its banner. */
    private readonly onDriver: (chatId: string, driver: RunDriver | null) => void = () => {}
  ) {}

  /**
   * Run `work` on a chat, after the run before it on that chat has finished writing.
   *
   * A run already in flight on the chat is aborted, but THIS run's controller is registered at once —
   * a Stop that arrives while it waits must find something to stop, and two starts waiting on the same
   * run must not both go. Stopped while it waited: `work` never runs and `queued()` answers instead.
   */
  async start<T>(
    chatId: string,
    work: (controller: AbortController) => Promise<T>,
    queued: () => T
  ): Promise<T> {
    this.controllers.get(chatId)?.abort()
    const controller = new AbortController()
    this.controllers.set(chatId, controller)
    const previous = this.finals.get(chatId)
    const run = (async (): Promise<T> => {
      try {
        await previous?.catch(() => undefined)
        if (controller.signal.aborted) return queued()
        return await work(controller)
      } finally {
        // Only our own controller: a superseding start may already have replaced it, and deleting
        // the NEW run's handle would make its Stop go dead.
        if (this.controllers.get(chatId) === controller) this.controllers.delete(chatId)
      }
    })()
    this.finals.set(chatId, run)
    try {
      return await run
    } finally {
      if (this.finals.get(chatId) === run) this.finals.delete(chatId)
    }
  }

  /** Stop the chat's run and the lanes registered under it (`<chatId>:<lane>`); resolves once it has written its end. */
  async cancel(chatId: string): Promise<void> {
    this.controllers.get(chatId)?.abort()
    this.controllers.delete(chatId)
    for (const [key, controller] of [...this.controllers]) {
      if (key.startsWith(`${chatId}:`)) {
        controller.abort()
        this.controllers.delete(key)
      }
    }
    await this.settled(chatId)
  }

  /** Resolves once the chat's current run (if any) has written its end. Never rejects. */
  async settled(chatId: string): Promise<void> {
    await this.finals.get(chatId)?.catch(() => undefined)
  }

  /** Whether the chat has a run in flight — a lane of it counts (the report writer's `<chatId>:<uuid>`). */
  isRunning(chatId: string): boolean {
    if (!chatId) return false
    return [...this.controllers.keys()].some((k) => k === chatId || k.startsWith(`${chatId}:`))
  }

  /** Mark who drives the chat's runs from now on; `null` hands it back to the panel. */
  setDriver(chatId: string, driver: DriverHandle | null): void {
    if (driver) this.drivers.set(chatId, driver)
    else this.drivers.delete(chatId)
    this.onDriver(chatId, this.driverOf(chatId))
  }

  /** The chat's driver as the chat shows it, or null when the panel drives it. */
  driverOf(chatId: string): RunDriver | null {
    const d = this.drivers.get(chatId)
    return d ? { kind: d.kind, id: d.id, label: d.label } : null
  }

  /** Hand a driven chat to the person at the window; false when nothing drives it. */
  async takeOver(chatId: string): Promise<boolean> {
    const d = this.drivers.get(chatId)
    if (!d) return false
    await d.takeOver()
    return true
  }

  /** The chat's Stop: a driven chat's driver halts its work; otherwise the run is cancelled. */
  async stop(chatId: string): Promise<void> {
    const d = this.drivers.get(chatId)
    if (d) await d.stop()
    else await this.cancel(chatId)
  }
}
