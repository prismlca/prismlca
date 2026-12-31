/**
 * One chat turn, start to finish, with everything it writes: the run record before and after, the
 * transcript, the answer — whoever starts the turn. The chat panel starts it through `ai:send`
 * (ipc/chat.ts); a caller that drives a chat without anyone at the window starts it directly, with its
 * own context (`ChatTurnContext`): a UI round-trip that answers no, the rules of an unattended run, a
 * turn id it chose first, a header for every backend call.
 *
 * Only ever one turn per chat in flight: the run host (runHost.ts) orders them.
 */
import { runAgent, newTurnId, type AgentDeps, type AgentEvent, type AgentResult } from './agent'
import { aiLog } from './aiLog'
import { findModel } from './models'
import { chatRunEffort } from './chatEffort'
import { getActiveProvider } from './providers/state'
import { pinnedToActiveWorkspace } from './workspacePin'
import type { Skill } from './systemPrompt'
import type { StoredTranscript } from './transcriptCarry'
import type { Interaction, UnattendedPolicy } from './unattended'
import type { RunDriver } from './runHost'
import { RESUMABLE_OUTCOMES, type ChatPlan, type ChatRun, type RunOutcome } from '../../shared/plan'
import type { AttachmentMeta } from '../../shared/ipc'
import { clampCost, clampRounds, getSettings } from '../settings'
import { computeDistances, distancesAvailable } from '../distance/service'
import { TurnBudget } from '../distance/types'
import { distanceKeys } from '../ipc/distance'
import { queryEurostatEol } from '../eurostat/service'
import { modelForActive, type AiIpcDeps } from '../ipc/shared'
import type { UiCallOpts } from '../ipc/uiBridge'
import { withChatTitle } from '../ipc/chatTitle'
import type { ProductPhoto } from './productPhoto'
import { modelStandingReader } from '../orchestration/modelStanding'

const enc = encodeURIComponent

/** What a turn is asked to do — the renderer's `ai:send` payload, plus what a driving caller adds. */
export interface ChatTurnRequest {
  chatId: string
  model: string
  activeDb: string | null
  history: Array<{ role: 'user' | 'assistant'; content: string }>
  userText: string
  attachments?: AttachmentMeta[]
  /** The photo of a batch run's product (productPhoto.ts). */
  photo?: ProductPhoto
  maxRounds?: number
  maxCostUsd?: number
  maxTokens?: number
  disabledTools?: string[]
  webSearch?: boolean
  webSearchAllowed?: boolean
  distancesAllowed?: boolean
  eurostatAllowed?: boolean
  focusTools?: boolean
  researchModel?: string
  reviewModel?: string
  maxResearchQuestions?: number
  backgroundDbs?: string[]
  withheldBackgrounds?: string[]
  libraryDbs?: string[]
  comparisonModels?: string[]
}

/** What the caller brings besides the request. The chat panel's context is `chatContext` in ipc/chat.ts. */
export interface ChatTurnContext {
  /** The backend transport. The turn pins it to the workspace it starts in (workspacePin.ts). */
  apiRequest: AiIpcDeps['apiRequest']
  /** Where the turn's events go (the window, which routes them by chat id). */
  emit: (ev: AgentEvent) => void
  /** The UI round-trip; `set_chat_title` is answered in main on top of it (chatTitle.ts). */
  callUiTool: (name: string, args: Record<string, unknown>, opts?: UiCallOpts) => Promise<any>
  getSkills: () => Promise<Skill[]>
  recordUsage?: AgentDeps['recordUsage']
  /** Messages the user typed while the turn works. Absent = none are taken; they stay queued. */
  takeSteering?: () => string[]
  /** Headers every backend request of the turn carries besides its own. */
  headers?: Record<string, string>
  /** Who drives this chat's turn, when it is not the panel — written into the run record. */
  driver?: RunDriver
  /** The turn id, chosen by the caller so it can be recorded before the turn starts. */
  turnId?: string
  /** Who is there to answer (unattended.ts); an unattended turn needs `policy`. */
  interaction?: Interaction
  policy?: UnattendedPolicy
  /** A frozen skill list for this turn instead of the live store. */
  skills?: Skill[]
  /**
   * The background this turn prefers, when the caller has its own modelling choice (a run's profile).
   * A modelling choice, not a guardrail: the cost, round and research ceilings stay the store's.
   */
  preferredBackground?: string
  /**
   * Store `userText` as the user's message before the turn starts. The chat panel stores it itself,
   * before it sends (so a failed store keeps the words in the input); a caller without a panel says so here.
   */
  storeUserMessage?: boolean
}

export interface ChatTurnResult {
  ok: boolean
  /** Whether the answer reached the chat store. */
  persisted: boolean
  /** The run's own result; absent when nothing ran. */
  result?: AgentResult
}

export async function runChatTurn(
  req: ChatTurnRequest,
  controller: AbortController,
  ctx: ChatTurnContext
): Promise<ChatTurnResult> {
  const extra = ctx.headers
  const transport: AiIpcDeps['apiRequest'] = extra
    ? (method, path, body, headers) => ctx.apiRequest(method, path, body, { ...extra, ...headers })
    : ctx.apiRequest
  // Every request of this turn names the workspace it started in (workspacePin.ts): after a switch
  // the backend refuses it instead of serving the model of the same name in the other workspace.
  const api = await pinnedToActiveWorkspace(transport)
  const emit = ctx.emit
  // Mutable: a tool of this run may rename the chat's own model, and the backend moves the stored
  // chat with it — everything this turn still writes has to follow (onModelRenamed below).
  let model = req.activeDb
  const chatPath = (): string | null => (model ? `/api/v1/ai/chats/${enc(model)}/${enc(req.chatId)}` : null)
  const chatBase = chatPath()
  const safe = (method: string, path: string, body?: unknown): Promise<{ status: number; body: unknown }> =>
    api(method, path, body).catch((e: unknown) => ({ status: 0, body: String(e) }))
  if (ctx.storeUserMessage && chatBase) {
    const stored = await safe('POST', `${chatBase}/messages`, {
      messages: [{ role: 'user', content: req.userText }]
    })
    if (stored.status === 0 || stored.status >= 400)
      throw new Error(
        `The message could not be stored in the chat (HTTP ${stored.status}), so nothing was sent.`
      )
  }
  // The chat's stored plan and run: the plan goes to the model
  // when the transcript has to be rebuilt, a stopped run becomes the "verify before you continue"
  // note — whatever the user typed; nothing here matches on the word "continue".
  let storedPlan: ChatPlan | null = null
  let storedTitle: string | undefined
  let resumeFrom: RunOutcome | undefined
  if (chatBase) {
    const { status, body } = await safe('GET', chatBase)
    if (status > 0 && status < 400 && body && typeof body === 'object') {
      const chat = body as { plan?: ChatPlan | null; run?: ChatRun | null; title?: unknown }
      storedPlan = chat.plan ?? null
      if (typeof chat.title === 'string' && chat.title.trim()) storedTitle = chat.title.trim()
      const run = chat.run
      if (
        run &&
        (run.state === 'stopped' || run.state === 'interrupted') &&
        run.outcome &&
        RESUMABLE_OUTCOMES.has(run.outcome)
      )
        resumeFrom = run.outcome
    }
  }
  const costLimit = clampCost(req.maxCostUsd)
  const runId = `run-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`
  const startedAt = new Date().toISOString()
  // Chosen now, not by the loop, so the record that says "running" already names the turn: a caller
  // that finds this run interrupted later reads its audit lines under this id.
  const turnId = ctx.turnId ?? newTurnId()
  const driver = ctx.driver ? { driver: ctx.driver } : {}
  const setRun = async (run: ChatRun): Promise<void> => {
    const base = chatPath()
    if (base) {
      const r = await safe('PUT', `${base}/run`, run)
      if (r.status === 0 || r.status >= 400) aiLog(`run state not saved (HTTP ${r.status})`)
    }
    emit({ chatId: req.chatId, type: 'run', run })
  }
  await setRun({
    runId,
    state: 'running',
    startedAt,
    costLimitUsd: costLimit || undefined,
    turnId,
    ...driver
  })
  const persistPlan = async (plan: ChatPlan | null): Promise<void> => {
    const base = chatPath()
    if (!base) return
    const r = await safe('PUT', `${base}/plan`, { plan })
    if (r.status === 0 || r.status >= 400) aiLog(`plan not saved (HTTP ${r.status})`)
  }
  // The transcript on disk, through the backend (snake_case on the wire, like every chat field).
  const transcriptStore = chatBase
    ? {
        load: async (): Promise<StoredTranscript | null> => {
          const { status, body } = await safe('GET', `${chatPath()}/transcript`)
          if (status === 0 || status >= 400 || !body || typeof body !== 'object') return null
          const t = body as {
            turn_id?: unknown
            history_after?: unknown
            messages?: unknown
            inspected?: unknown
            scored?: unknown
          }
          if (!Array.isArray(t.history_after) || !Array.isArray(t.messages)) return null
          return {
            turnId: String(t.turn_id ?? ''),
            historyAfter: t.history_after as StoredTranscript['historyAfter'],
            messages: t.messages as StoredTranscript['messages'],
            // Absent in a file written before the record was kept: the agent then falls back.
            ...(Array.isArray(t.inspected)
              ? { inspected: t.inspected as NonNullable<StoredTranscript['inspected']> }
              : {}),
            ...(Array.isArray(t.scored)
              ? { scored: t.scored as NonNullable<StoredTranscript['scored']> }
              : {})
          }
        },
        save: async (_id: string, t: StoredTranscript): Promise<void> => {
          const r = await safe('PUT', `${chatPath()}/transcript`, {
            turn_id: t.turnId,
            history_after: t.historyAfter,
            messages: t.messages,
            inspected: t.inspected,
            scored: t.scored
          })
          if (r.status === 0 || r.status >= 400) throw new Error(`HTTP ${r.status}`)
        }
      }
    : undefined
  // The distances tool exists for this run only when three things agree: the chat's toggle, the
  // app setting, and a geocoding key. Otherwise nothing is injected and the model is never told
  // (toolSpecs drops the spec, the system prompt drops the bullet). One call budget per run.
  const transportSettings = getSettings().transport
  const keys = distanceKeys()
  const distancesOn =
    req.distancesAllowed !== false &&
    transportSettings.toolEnabled &&
    distancesAvailable(transportSettings, keys)
  const turn = new TurnBudget(transportSettings.perTurnCalls)
  const distances = distancesOn
    ? (mode: unknown, pairs: unknown): Promise<unknown> =>
        computeDistances(mode, pairs, {
          settings: transportSettings,
          keys,
          turn,
          backend: api,
          // Stop reaches the geocoding and routing still queued in their gates.
          signal: controller.signal
        })
    : undefined
  // Same rule for Eurostat: chat toggle ∧ app setting, or the model never hears of the tool. No
  // key and no budget — the API is public and the client caches each slice for a day.
  const eurostatOn = req.eurostatAllowed !== false && getSettings().eurostatEnabled
  const eurostat = eurostatOn ? (args: unknown): Promise<unknown> => queryEurostatEol(args) : undefined
  let persisted = true
  // The guardrails are the store's, not the caller's: a request may ask for *less* than the
  // stored ceiling and never for more. Before this they were whatever the renderer sent, which
  // meant the side being limited set the limit.
  const result = await runAgent(
    {
      ...req,
      photosAllowed: () => !!getSettings().productPhotosEnabled,
      maxCostUsd: clampCost(req.maxCostUsd),
      maxRounds: clampRounds(req.maxRounds),
      disabledTools: req.disabledTools ?? getSettings().disabledTools,
      // Same rule as the tool list: the store is the truth, the caller may only echo it —
      // and a choice belonging to the inactive provider reads as '' (see modelForActive).
      researchModel: modelForActive(req.researchModel ?? getSettings().researchModel),
      reviewModel: modelForActive(req.reviewModel ?? getSettings().reviewModel),
      // Cost guardrail, so the store decides — the renderer may echo it, never raise it.
      maxResearchQuestions: getSettings().maxResearchQuestions,
      researchWebLookups: getSettings().researchWebLookups,
      // Same: how many web lookups the provider may run inside one reply (V398).
      webLookupsCap: getSettings().webLookupsPerAnswer,
      distancesAvailable: distancesOn,
      // The store's, not the caller's: a preference is a modelling decision the user made once.
      preferredBackground: ctx.preferredBackground ?? getSettings().preferredBackground,
      eurostatAvailable: eurostatOn,
      // The run decides the plan tool against the model it resolves itself (agent.ts).
      planToolOverrides: getSettings().planToolByModel,
      plan: storedPlan,
      chatTitle: storedTitle,
      resumeFrom,
      // The store's, never the caller's: whether the card is shown is a guardrail.
      approval: getSettings().chatApproval,
      // Per EFFECTIVE model id — the one runAgent resolves and sends (a stored id from the other
      // provider falls back to the active provider's default, and so must its effort). Never
      // below the model's chat floor, whatever is stored (V486).
      reasoningEffort: chatRunEffort(
        findModel(req.model, getActiveProvider()),
        getSettings().reasoningEffort
      ),
      turnId,
      interaction: ctx.interaction,
      policy: ctx.policy,
      skills: ctx.skills,
      signal: controller.signal
    },
    {
      apiRaw: api,
      callUiTool: withChatTitle(ctx.callUiTool, {
        chatPath,
        request: safe,
        announce: (title) => emit({ chatId: req.chatId, type: 'title', title })
      }),
      emit,
      getSkills: ctx.getSkills,
      recordUsage: ctx.recordUsage,
      distances,
      eurostat,
      persistPlan,
      onModelRenamed: (name) => {
        model = name
      },
      transcriptStore,
      takeSteering: ctx.takeSteering,
      // Where the chat's model stands in an orchestration portfolio, read only with the mode switched on.
      modelStanding: modelStandingReader(() => getSettings().orchestrationEnabled)
    }
  )
  // Persist the assistant's answer (or the partial text of a stopped run) from HERE, not the
  // renderer — so it survives even when the user switches views/models mid-run and the chat
  // component is unmounted when the run finishes. ALWAYS, even with no prose: a run stopped
  // while still calling tools used to leave no record at all — no trace, no cost, and a
  // history the carried transcript could not match.
  if (model) {
    const saved = await api('POST', `/api/v1/ai/chats/${enc(model)}/${enc(req.chatId)}/messages`, {
      // The tool trace rides along, so a reloaded chat can still explain HOW the answer
      // came about — otherwise diagnosing a bad call means reproducing it against a
      // live model.
      // Cost too: the limit is per RUN, so "what did that answer cost" is the question the
      // user has, and the per-model monthly total in Settings cannot answer it after a reload.
      messages: [
        {
          role: 'assistant',
          content: result.text,
          tools: result.trace.length ? result.trace : undefined,
          cost: result.cost,
          research_cost: result.researchCost,
          // And what it consumed. The chat header adds these up over the conversation;
          // without them on the message the total would reset on every reload, because
          // the monthly ledger in Settings is per model and cannot tell two chats apart.
          // snake_case because this crosses into the backend, where the report and chat
          // APIs are snake_case throughout. The agent's own event keeps camelCase.
          prompt_tokens: result.promptTokens,
          cached_tokens: result.cachedTokens,
          completion_tokens: result.completionTokens,
          // How full the context was at the end — the chat header's meter after a reload.
          context_tokens: result.contextTokens,
          // Which endpoint served it — the answer to "why was this run four times slower
          // than the last one", which nothing else recorded can give after the fact.
          provider: result.provider,
          // The run's turn id — the key its transcript is stored under — and, when it did
          // not finish, why (the renderer puts Continue next to that message).
          turn_id: result.turnId,
          outcome: result.outcome !== 'answered' ? result.outcome : undefined,
          // Why a failed run failed — the window's message is gone after a reload, this stays.
          error: result.error
        }
      ]
    }).catch((e: unknown) => ({ status: 0, body: e instanceof Error ? e.message : String(e) }))
    if (saved.status === 0 || saved.status >= 400) {
      // Said, not swallowed: the answer is on screen and gone after the next reload, and the
      // user has to hear that now. After 'done' the renderer holds no
      // partial text, so the error event adds no second message — only the notice.
      persisted = false
      const detail = (saved.body as { error?: { message?: string } } | null)?.error?.message
      emit({
        chatId: req.chatId,
        type: 'error',
        message:
          'The answer could not be saved to this chat' +
          (saved.status
            ? ` (HTTP ${saved.status}${detail ? `: ${detail}` : ''})`
            : ` (${String(saved.body)})`) +
          ' — it is shown here, but will be missing after a reload.'
      })
    }
  }
  // How it ended, as a record: 'idle' after an answer, 'stopped' after anything else — the
  // card and the Continue button read this, never the italic note in the text.
  await setRun({
    runId,
    state: result.outcome === 'answered' ? 'idle' : 'stopped',
    outcome: result.outcome,
    startedAt,
    endedAt: new Date().toISOString(),
    costUsd: result.cost,
    costLimitUsd: costLimit || undefined,
    turnId: result.turnId,
    ...driver
  })
  // A message queued in the instant between the loop's last check and its end — or while the
  // user pressed Stop — STAYS queued: the chip keeps showing it, and the next run on this chat
  // delivers it in its first round. Never resent on its own: a run that starts itself after Stop,
  // or against whatever model the panel shows by then, is the wrong kind of helpful.
  return { ok: true, persisted, result }
}
