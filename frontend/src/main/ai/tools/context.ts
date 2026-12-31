/**
 * Tool registry for the in-app assistant.
 *
 * Two kinds of tools:
 *   - BACKEND tools call the PrismLCA FastAPI over the existing authenticated channel (`ctx.api`).
 *     Mutations pass `source: "ai"` so they land in the undo stack + audit log tagged as AI.
 *   - UI tools ask the renderer to perform a canvas/results action (`ctx.ui`) — screenshot,
 *     jump-to-process, auto-layout, set up result views, trigger the canvas Calculate.
 *
 * Each tool returns a compact result (trimmed to stay token-efficient). Tool RESULTS are strings
 * (JSON or short prose); the screenshot tool returns an image part handled specially by the agent.
 *
 * One tool (`research_bom`) is backed by a SUB-AGENT — an isolated, web-search-only LLM loop in
 * subagent.ts. That is the whole extent of "multi-agent" here: a sub-agent is simply a tool whose
 * implementation is another loop, so the main loop stays untouched. It is INJECTED via `ctx.research`
 * rather than imported, which keeps this module import-free: it can be loaded (and bundled) without
 * pulling in Electron or the network layer.
 */

import type { ChatPlan } from '../../../shared/plan'
import type { ModelScope } from '../modelScope'
import type { ScoredRecord } from './advice/scored'
import type { RangeCheck } from './groups/reviewRange'
import type { WebRecord } from '../providers/types'
import type { LegOutcome } from '../bomBalance'
import type { Interaction, ReviewAside, ReviewFrame, ReviewPast } from '../unattended'

/** What a model is told about where a model stands before it changes it (`ToolCtx.modelStanding`). */
export interface ModelStanding {
  /** The sentences the model reads. */
  note: string
  /** A change would alter the standing (an accepted model goes outdated): the chat repeats only those
   *  before each turn; the rest is said where a model asks where it is. */
  atStake: boolean
  /** The model it is about: the one asked about by name, or the one holding the input asked about. */
  database: string
}

/** What `modelStanding` is asked about: a model by name, or the model holding an input a tag selection names by
 *  its uid alone (the backend finds that one by searching every model). */
export type StandingTarget = string | { uid: string }

export interface ToolCtx {
  /** Authenticated backend call; resolves the JSON body or throws a readable error. */
  api: (method: string, path: string, body?: unknown) => Promise<any>
  /** Ask the renderer to run a UI action; resolves its result (or throws). */
  ui: (name: string, args: Record<string, unknown>) => Promise<any>
  /** The foreground model (database) currently open on the canvas, if any.
   *
   *  MUTABLE on purpose: a rename of this very model changes it mid-run. It used to be captured at
   *  the start and never touched, so after `manage_model action="rename"` every tool that falls back
   *  to it asked for a model that no longer existed — measured: two `edit_parameter`
   *  batches refused with "Model '…' does not exist" while `get_current_model` still reported the
   *  old name, and the run's escape was to rename BACK, silently undoing the answer the user had
   *  just given to the assistant's own question (V275). */
  activeDb: string | null
  /**
   * The chat's model fence (modelScope.ts): set by the in-app chat only, absent in an MCP session.
   * The own model is `activeDb` — read live, so a rename carries the fence along.
   */
  scope?: ModelScope
  /** Set for an external agent's session (MCP): the skills written for external agents only are
   *  offered there and nowhere else (`get_skill`). */
  external?: boolean
  /** The chat model driving this run — recorded as provenance where a tool writes prose that a
   *  reader may want to attribute (the study's goal & scope, V128). */
  model?: string
  /** Whether web search is allowed at all (the app-wide kill switch in Settings → AI → Chat). */
  webSearchAllowed?: boolean
  /** Whether the `distances` tool may run in this chat (per-chat toggle ∧ app setting ∧ a key).
   *  False also removes the tool from the offered specs (focus.ts) — the guard in `run` is for a
   *  stale request only. */
  distancesAvailable?: boolean
  /** Measure transport legs (injected by the chat IPC, which binds the run's call budget and the
   *  user's keys; see main/distance/service). Absent outside a real run. */
  distances?: (mode: unknown, pairs: unknown) => Promise<unknown>
  /** Whether the `eurostat_eol` tool may run in this chat (per-chat toggle ∧ app setting). False
   *  also removes it from the offered specs (focus.ts); the guard in `run` is for a stale request. */
  eurostatAvailable?: boolean
  /** Query Eurostat's waste tables (injected by the chat IPC; see main/eurostat/service). */
  eurostat?: (args: unknown) => Promise<unknown>
  /** The user's own library databases (My processes) this chat released; empty = withheld. */
  libraryDbs?: string[]
  /** The read-only background databases released to this chat (ecoinvent and/or BAFU) — the ones a search covers. */
  backgroundDbs?: string[]
  /** The background the user prefers when several are released (Settings → Modelling); '' = none.
   *  It steers by a prompt rule only — search hits are neither marked nor reordered. */
  preferredBackground?: string
  /** How many research questions one research_web call may fan out in parallel (Settings). */
  maxResearchQuestions?: number
  /**
   * Background datasets this run has opened with `get_process_details`, as `database` + NUL + `code` (see inspectedKey).
   * Injected and seeded by the agent from the carried transcript, so a dataset read in an earlier
   * turn still counts as read. The contribution list uses it to say which of the datasets that
   * actually carry the result have never been looked at — see `contribution`. Readers ask through
   * advice/opened.ts, which also counts a market as opened when a producer behind it is in here.
   */
  inspected?: Set<string>
  /**
   * The LCIA indicators this run has scored, per model (advice/scored.ts). Owned by the run and seeded
   * from the carried transcript like `inspected`; the review dossier names them all, not just the one
   * its hotspot analysis uses.
   */
  scored?: ScoredRecord
  /**
   * Background searches this run has already run, keyed by the query's content words (the backend
   * returns them as `content_terms`). Owned by the run, like `inspected`.
   *
   * The byte-level repeat guard in the agent loop cannot see a repeat that travels inside a batch:
   * in a real apple-sauce run "apple juice" was searched six times and "tinplate" six times,
   * across five different `search_background` calls, and no two of those calls were identical. Three
   * whole rounds went on re-asking for two materials that are not in ecoinvent 3.12. This says only
   * what the run has already asked — never anything about the database.
   */
  searched?: Map<string, { query: string; hits: number }>
  /**
   * Whether this run has already been shown the dimension_check boilerplate note once. MUTABLE like
   * `activeDb`: the first formula write of a run keeps the full sentence, every later one keeps only
   * the data fields (`amount_must_be_in`, `parameter_units`) — those change per formula, the sentence
   * never does, and it rode along on 13 of 75 answers in one run (V282).
   */
  unitNoteSaid?: boolean
  /**
   * Whether this run has already explained the link-time reminder (advice/linkReminder.ts). MUTABLE like
   * `unitNoteSaid`: the first answer naming unopened links carries the paragraph, later ones one sentence.
   */
  linkReminderExplained?: boolean
  /**
   * The user has already confirmed THIS call on an approval card (MCP sessions, approval mode): a
   * tool that would ask again before an irreversible step — the custom-method deletes — skips its
   * own question. Set by the session for the duration of one call, never by a tool.
   */
  preApproved?: boolean
  /**
   * The model round of the call: set by the agent loop before each request, the same for every call of one
   * reply, which all run before the model reads any of their answers. A tool that must know whether the model
   * has seen an earlier answer compares it (orchestration/knowledgeShown.ts). Absent outside the chat's loop.
   */
  round?: number
  /** No reply follows this round's: a tool that would answer with a question decides without it. */
  lastRound?: boolean
  /**
   * Every round whose tool answers the model never read: the loop dropped them to fit the context before its
   * next reply (agent.ts, the overflow rescue), leaving a summary in their place. Kept for the whole run, so a
   * tool that reads it late misses none.
   */
  unreadRounds?: number[]
  /**
   * The conversation's character budget (`compactThreshold`), of which one tool answer may take a share
   * (resultBudget.ts): for a tool that fits its answer to what reaches the model whole. Absent outside the chat's
   * loop.
   */
  conversationChars?: number
  /**
   * The version of the thing the approval card described as going (a chapter's text), where the card
   * named one: a tool that deletes it runs only while it is still that version. Set with
   * `preApproved`, for the same one call.
   */
  approvedFor?: string
  /**
   * What the app window shows right now — view, selection, results — for `get_current_model` in an
   * external session (Figma's lesson: the selection IS the context a local server has and a cloud
   * one does not). Absent in the chat, whose renderer already sends the active model.
   */
  appState?: () => Promise<Record<string, unknown> | null>
  /**
   * Where a model stands in a workflow beyond the model itself — a portfolio of the orchestration mode,
   * where any change marks an accepted model outdated — read through this session's transport. Absent, null
   * (nothing to tell) or undefined (not asked, or no answer) = nothing to say. `get_current_model` and opening
   * another model say it.
   */
  modelStanding?: (target: StandingTarget) => Promise<ModelStanding | null | undefined>
  /**
   * A frozen skill list for this run: `get_skill` serves these and never asks the store, so every turn
   * of a run reads the text it started with. Absent = the enabled skills, read when asked.
   */
  skills?: ReadonlyArray<{ id?: string; name: string; description: string; content: string }>
  /**
   * The chat's plan — read the accepted revision, write the next one (persisted and shown by the
   * caller). Injected by the chat loop only; absent in an MCP session, where the external client
   * keeps its own task list, so the `plan` tool answers that it is not available. `explanation` is
   * what the model said about the change, passed through for the event/trace.
   */
  plan?: {
    current: () => ChatPlan | null
    update: (next: ChatPlan | null, explanation?: string) => Promise<void>
  }
  /**
   * The title `set_chat_title` gave this chat during the run. MUTABLE: set by that tool once the
   * chat IPC answered it (main/ipc/chatTitle.ts), read by `plan` as the title of a first plan sent
   * without one.
   */
  chatTitle?: string
  /**
   * Run the web-research sub-agent (injected by the agent, which binds the run's abort signal).
   * Absent outside a real run — the tool then reports that research is unavailable.
   */
  research?: (opts: {
    product: string
    context?: string
    totalMassKg?: number
    components?: string[]
    maxComponents?: number
    domains?: string[]
    recipe?: { of?: string; mass_kg?: number; ingredients?: string[] }
    /** Parts the chat already has a mass for, one outcome each (bomKnownParts.ts). */
    known?: LegOutcome[]
    /** Whether a known part's page is on the chat's own record. */
    onChatRecord?: (url: string) => boolean | undefined
  }) => Promise<unknown>
  /** Run the generic web-research sub-agent (injected, same reasoning as `research`). */
  researchWeb?: (opts: {
    question: string
    context?: string
    allowUnsourced?: boolean
    index?: number
    total?: number
    domains?: string[]
  }) => Promise<unknown>
  /** Have a prepared dossier judged by the reviewer (injected; one toolless model pass with a clock and
   *  one restart, see reviewRun.ts). The outcome travels with the text so "found nothing", "said
   *  nothing" and "ran out of time" stay different answers — see `reviewDossier`. */
  review?: (opts: { dossier: string; system?: string }) => Promise<{
    text: string
    outcome: 'ok' | 'empty' | 'error' | 'timeout'
    /** Cut off at a deadline: what the reviewer wrote by then, findings it had not reached missing. */
    partial?: boolean
    finish_reason?: string
    reasoning_chars: number
    attempts: number
    ms: number
    error?: string
  }>
  /** The model this run's reviews go to — the review model chosen in Settings, or the provider's default.
   *  A review that came back without a result is not repeated with the same one on an unchanged model. */
  reviewModel?: string
  /**
   * The in-app chat this run belongs to; absent in an MCP session. A review is logged with it, and a
   * later review in the SAME chat is shown that one's findings and outcomes — never another chat's,
   * whose reasons this conversation has not seen.
   */
  chatId?: string
  /** Who is there to answer (unattended.ts); absent = a chat. An unattended run needs its review on record:
   *  `review_model` fails there when the log entry cannot be written, where a chat goes on without it. */
  interaction?: Interaction
  /** An unattended run's word to the reviewer about what was settled from outside (unattended.ts): a
   *  section of the review dossier, and its tags, logged with the review. Absent in a chat and in an MCP
   *  session. */
  reviewFrame?: ReviewFrame
  /** What an unattended run knows of the model from before this chat (unattended.ts). Absent in a chat and in an MCP
   *  session. */
  reviewPast?: ReviewPast
  /** What an unattended run's reviewer is also asked, apart from the model (unattended.ts). Absent in a chat and in
   *  an MCP session. */
  reviewAside?: () => Promise<ReviewAside | null>
  /** An unattended run's second look at a model far off its family's literature range (unattended.ts,
   *  reviewRange.ts). Absent in a chat and in an MCP session. */
  reviewReference?: (database: string) => Promise<RangeCheck | null>
  /** An unattended run's word to the builder before a review runs (unattended.ts). Absent in a chat and in an MCP
   *  session. */
  beforeReview?: (
    database: string,
    call: Pick<ToolCtx, 'chatId' | 'round' | 'unreadRounds'>
  ) => Promise<string | null>
  /** The provider's web lookups inside this chat's replies, oldest first, as far as its carried rounds
   *  hold them (webLookups.ts) — the review dossier lists them. Absent in an MCP session, whose client
   *  runs its own searches. */
  webLookups?: () => WebRecord[]
  /** The research tools' answers in this chat, parsed, as far as its carried rounds hold them: the pages they vouch
   *  for back a known part of a bill of materials (bomChatRecord.ts). Absent in an MCP session. */
  researchAnswers?: () => unknown[]
}

export interface Tool {
  spec: {
    type: 'function'
    function: { name: string; description: string; parameters: Record<string, unknown> }
  }
  /**
   * What the tool's `run` actually needs, for the manifest (docs/ai-tool-manifest.json): absent
   * means a thin HTTP wrapper an external agent could call directly; 'ui' means it drives the
   * renderer via ctx.ui and only works inside the app window; 'subagent' means it is backed by a
   * nested LLM pass (research legs, the reviewer) an external agent would have to reimplement.
   * A field on the tool rather than a name list in the dump script — the hand-kept list had
   * already drifted (canvas_view was listed by its four IMPL action names, which are not tools).
   */
  surface?: 'ui' | 'subagent'
  /**
   * The same call sent again unchanged is meaningful: its answer moves without this session doing
   * anything (a computation finishing in the background, a report the user edits in the app). The
   * repeat guard lets it through, as it does a job's status poll.
   */
  repeatable?: boolean
  /**
   * What a call does, for a tool that reaches a session through its tool slot (`extraTools`) and so has
   * no row in tools/effects.ts. Without it such a tool counts as irreversible, like any unknown name.
   * Registry and MCP tools leave it out: their effects live in the one table the manifest reads.
   */
  effectOf?: (args: Record<string, unknown> | undefined) => 'read' | 'write' | 'irreversible'
  /**
   * Returns a string result, {image} for a vision screenshot (with `result` when the text beside it says
   * more than that it was taken), {result, transcript} where
   * `transcript` is Markdown appended to the assistant's visible text (used by ask_user so the
   * question + answer survive in the chat history), or {result, notice} where `notice` is a line
   * the chat shows on the tool-call row itself — the attribution a data provider requires to be
   * DISPLAYED, which a collapsed result preview is not (the distances tool).
   */
  run: (
    args: any,
    ctx: ToolCtx
  ) => Promise<
    | string
    | { image: string; result?: string }
    | { result: string; transcript: string }
    | { result: string; notice: string }
    /** Ends the run: the executor answers the rest of the model's reply with "not run", and the loop
     *  stops after this result (agent.ts). For a tool whose call IS the end of the work. */
    | { result: string; terminal: true }
  >
}
