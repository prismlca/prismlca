/**
 * The chat panel's IPC surface: start a turn (the turn itself is chatTurn.ts, ordered per chat by the
 * run host), queue what the user types while it works, stop it or take it over, transcribe a recording.
 * `ai:isRunning` and `ai:cancel` answer from the run host (runHost.ts).
 */
import { ipcMain } from 'electron'

import { aiLog } from '../ai/aiLog'
import { runChatTurn, type ChatTurnRequest } from '../ai/chatTurn'
import { drivenRefusal, type RunHost } from '../ai/runHost'
import { addAttachments } from '../ai/attachments'
import { attachGrants } from '../attachGrants'
import { transcribeAudio } from '../ai/client'
import type { AgentEvent } from '../ai/agent'
import type { Skill } from '../ai/systemPrompt'
import { recordCost, recordUsage } from '../ai/usage'
import type { AiIpcDeps } from './shared'
import type { UiBridge, UiCallOpts } from './uiBridge'

// The ask timeout moved to uiBridge.ts with the round-trip; re-exported for its importers.
export { ASK_USER_TIMEOUT_MS } from './uiBridge'

export interface ChatIpcControl {
  /**
   * Once the backend is up: every chat whose run was still `running` when PrismLCA last closed is
   * marked `interrupted`, so its card shows the stop and offers Continue.
   * A run never survives the process; the record saying it
   * does is the one lie this corrects.
   */
  onBackendReady: () => Promise<void>
}

export function registerChatIpc(deps: AiIpcDeps, host: RunHost, bridge: UiBridge): ChatIpcControl {
  // The UI round-trip and the record of open questions live in the bridge (uiBridge.ts), created by
  // registerAi and shared with the MCP server's sessions — one 'ai:ui-result' handler, one counter.
  const callUiTool = (name: string, args: Record<string, unknown>, opts?: UiCallOpts): Promise<any> =>
    bridge.call(name, args, opts)

  /**
   * What the user typed into a chat while its run was working, per chat, until the loop takes it at
   * the next round boundary (agent.ts `deliverSteering`). Main keeps it, not the renderer: the run
   * outlives the window, and a message queued before a reload must still reach the model.
   */
  const steers = new Map<string, string[]>()
  const emitSteer = (chatId: string): void =>
    deps.getWindow()?.webContents.send('ai:event', {
      chatId,
      type: 'steer',
      queued: [...(steers.get(chatId) ?? [])]
    } satisfies AgentEvent)
  // Renderer → main: queue a message for the chat's turn. Queued whether or not a run is in flight
  // at this instant — a run that ended between the renderer's check and this call would otherwise
  // drop the words — and taken by the chat's next round or next run
  // (agent.ts `deliverSteering`). Only an empty text is refused.
  ipcMain.handle('ai:steer', (_e, chatId: string, text: string) => {
    const t = typeof text === 'string' ? text.trim() : ''
    // A driven chat takes no words from the window: they would reach the driver's model as the user's.
    if (!chatId || !t || host.driverOf(chatId)) return { queued: false }
    steers.set(chatId, [...(steers.get(chatId) ?? []), t])
    emitSteer(chatId)
    return { queued: true }
  })
  // Take one queued message back (the chip's ✕); without an index, the whole queue.
  ipcMain.handle('ai:unsteer', (_e, chatId: string, index?: number) => {
    const list = steers.get(chatId) ?? []
    const next = typeof index === 'number' ? list.filter((_, i) => i !== index) : []
    if (next.length) steers.set(chatId, next)
    else steers.delete(chatId)
    emitSteer(chatId)
    return { queued: next }
  })
  ipcMain.handle('ai:steerQueue', (_e, chatId: string) => [...(steers.get(chatId) ?? [])])

  const getSkills = async (): Promise<Skill[]> => {
    const { status, body } = await deps.apiRequest('GET', '/api/v1/ai/skills?enabled=true')
    if (status >= 400 || !body) return []
    const list = (body as any).skills
    return Array.isArray(list) ? list : []
  }

  // Renderer → main: take the files the user just attached. Paths in, descriptions out — the bytes
  // are read here and stored by the backend, so nothing large ever crosses this bridge (see
  // ai/attachments.ts). Called when the file is attached, not when the message is sent, because the
  // size warning has to be on the chip while the user is still typing.
  // Only paths the user handed over in this session are read — picked in a PrismLCA file dialog or
  // dropped onto the chat — and each pick or drop is good for one read (attachGrants.ts).
  // Anything else comes back as a refused chip, never as a read.
  ipcMain.handle('ai:attach', async (_e, paths: string[]) =>
    addAttachments(
      Array.isArray(paths) ? paths.filter((p) => typeof p === 'string') : [],
      deps.apiRequest,
      (p) => attachGrants.take(p)
    )
  )

  // Renderer → main: run one chat turn. Streams deltas/tool events on 'ai:event'; resolves at end.
  // `distancesAllowed`/`eurostatAllowed` in the request are the per-chat toggles (the "+" menu); the
  // store, the keys and the app setting still decide (chatTurn.ts).
  ipcMain.handle('ai:send', (_e, req: ChatTurnRequest) => {
    // A chat something else drives (a batch run) is not the panel's to send into until it is taken over.
    const driver = host.driverOf(req.chatId)
    if (driver) throw new Error(drivenRefusal(driver))
    return host.start(
      req.chatId,
      async (controller): Promise<{ ok: boolean; persisted: boolean }> => {
        const { ok, persisted } = await runChatTurn(req, controller, {
          apiRequest: deps.apiRequest,
          emit: (ev) => deps.getWindow()?.webContents.send('ai:event', ev),
          callUiTool,
          getSkills,
          // The leg (main, research, review, summary) is the batch ledger's; the monthly ledger books the
          // whole turn under modelling.
          recordUsage: (m, u) => recordUsage(m, u),
          takeSteering: () => {
            const list = steers.get(req.chatId) ?? []
            if (!list.length) return []
            steers.delete(req.chatId)
            emitSteer(req.chatId)
            return list
          }
        })
        return { ok, persisted }
      },
      // Stopped while queued: nothing starts, nothing is written.
      () => ({ ok: false, persisted: false })
    )
  })

  // Renderer → main: transcribe a voice recording (the OpenRouter key stays in main). The whole
  // recording arrives as one buffer — deliberately no streaming, matching the record-then-send UX.
  ipcMain.handle(
    'ai:transcribe',
    async (_e, payload: { data: ArrayBuffer; format: string; language?: string }) => {
      const b64 = Buffer.from(payload.data).toString('base64')
      const { text, cost, model } = await transcribeAudio({
        data: b64,
        format: payload.format,
        language: payload.language
      })
      // Booked under the model the transport actually used — the providers transcribe with
      // different models, and a ledger row naming the wrong one is worse than none.
      if (typeof cost === 'number') recordCost(model, cost)
      return { text }
    }
  )

  // Whether a chat has a run in flight. The renderer used to derive this from its OWN start — a
  // `useState` set when it sent the message — so a reload dropped it to false while the run carried
  // on in this process: no run bar, no thinking dots, and no Stop button, which means the run could
  // not be stopped and a question it asked had nobody to answer it. The transcript recovered on the
  // next event because it hangs off the chat id; these three did not, because they hung off the
  // start (V274). The truth lives here, in `controllers`.
  ipcMain.handle('ai:isRunning', (_e, chatId: string) => host.isRunning(chatId))

  // Report writers register per call under '<chatId>:<uuid>', so a Stop on 'report:ai' cancels them all —
  // the Stop button means "stop the run", not "stop the newest lane". Resolves only once the stopped run
  // has written its record and transcript, so the renderer's re-enabled input cannot start a turn the
  // old one then writes over.
  // On a driven chat, Stop halts the driver's work instead (runHost.ts `stop`), which can be resumed.
  ipcMain.handle('ai:cancel', async (_e, chatId: string) => {
    await host.stop(chatId)
    return { ok: true }
  })

  // "Take over" on a chat another caller drives (the chat's driver strip): that caller's own operation —
  // it stops driving, lets its work settle and hands the chat to the person at the window. Not a Stop.
  ipcMain.handle('ai:takeOver', async (_e, chatId: string) => ({ ok: await host.takeOver(chatId) }))
  // Who drives a chat right now, for a panel that mounts while it is driven; changes arrive as events.
  ipcMain.handle('ai:driverOf', (_e, chatId: string) => host.driverOf(chatId))

  return {
    onBackendReady: async () => {
      const { status, body } = await deps
        .apiRequest('POST', '/api/v1/ai/chat-runs/mark-interrupted')
        .catch((e: unknown) => ({ status: 0, body: String(e) }))
      if (status === 0 || status >= 400) {
        aiLog(`interrupted-run sweep failed (HTTP ${status})`)
        return
      }
      const count = (body as { count?: number } | null)?.count ?? 0
      if (count) aiLog(`${count} chat run(s) marked interrupted from the previous session`)
    }
  }
}
