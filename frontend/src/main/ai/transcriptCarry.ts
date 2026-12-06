/**
 * The transcript a chat carries from one turn to the next: the real message array of the last turn —
 * tool calls and results included — kept in memory and, through the chat's store, on disk, and handed
 * back only when the next turn's prose history is the one this transcript ended with.
 *
 * What it owns: matching a stored transcript to the history a turn arrives with, repairing calls left
 * without a result, fitting a transcript under the store's limit by whole rounds, and keeping it after
 * every exit of a run. The agent loop (agent.ts) takes it at the start of a turn and keeps it at the end.
 */
import type { AttachmentMeta } from '../../shared/ipc'
import { formatPlanForModel, type ChatPlan } from '../../shared/plan'
import { aiLog } from './aiLog'
import { KEEP_ROUNDS, compactMessages, latestPlanResult } from './contextBudget'
import { inspectedForTranscript, type InspectedDataset } from './inspectedAcrossTurns'
import type { ChatMessage } from './providers/types'
import { scoredForTranscript, type ScoredEntry } from './tools/advice/scored'
import type { ToolCtx } from './tools'

/** The transcript on disk (chat IPC → backend `…/transcript`). */
export interface TranscriptStore {
  load: (chatId: string) => Promise<StoredTranscript | null>
  save: (chatId: string, t: StoredTranscript) => Promise<void>
}

export type HistoryTurn = { role: 'user' | 'assistant'; content: string; attachments?: AttachmentMeta[] }

/** What `keepTranscript` keeps — in memory and, through the store, on disk. */
export interface StoredTranscript {
  turnId: string
  historyAfter: HistoryTurn[]
  messages: ChatMessage[]
  /** The datasets the chat has opened so far (inspectedAcrossTurns.ts); absent in a transcript kept before it was stored. */
  inspected?: InspectedDataset[]
  /** The indicators the chat has scored so far (advice/scored.ts); absent in a transcript kept before it was stored. */
  scored?: ScoredEntry[]
}

/** Upper bound of a transcript file; above it whole rounds are dropped, never bytes (see boundTranscript). */
export const TRANSCRIPT_MAX_BYTES = 6 * 1024 * 1024

/**
 * The last turn's real message array per chat — tool calls and tool results included.
 *
 * The renderer's `history` is prose only (that is what it displays and persists), so without this
 * the model starts every follow-up blind to what it just did. Rather than widen the IPC contract
 * and push tool payloads into renderer storage, main keeps the transcript and hands it back only
 * when the renderer's history is EXACTLY the history this transcript ended with. Any divergence —
 * app restart, a reloaded chat, an edited or deleted message, a different chat reusing an id —
 * misses and falls back to the prose history, which is always correct if larger.
 *
 * Bounded twice over: a handful of chats here, and the context window inside a turn (compaction).
 */
const transcripts = new Map<string, StoredTranscript>()
const MAX_TRANSCRIPTS = 8

/**
 * The prose that matters for matching: an assistant turn with NO text (a run stopped while it was
 * still calling tools) is dropped on both sides, because whether the renderer shows such a turn as
 * an empty bubble or not at all is its business, and a transcript must not be lost over it.
 */
const proseOf = (h: HistoryTurn[]): HistoryTurn[] => h.filter((m) => !(m.role === 'assistant' && !m.content))

export function sameHistory(a: HistoryTurn[], b: HistoryTurn[]): boolean {
  const x = proseOf(a)
  const y = proseOf(b)
  if (x.length !== y.length) return false
  return x.every((m, i) => m.role === y[i].role && m.content === y[i].content)
}

/**
 * Every tool call has its result and every result has its call — the shape a provider accepts. A
 * transcript that fails this is not repaired, it is dropped (and the turn rebuilt from prose).
 */
export function wellPaired(messages: ChatMessage[]): boolean {
  const open = new Set<string>()
  for (const m of messages) {
    if (m.role === 'assistant' && m.tool_calls) for (const tc of m.tool_calls) open.add(tc.id)
    else if (m.role === 'tool') {
      if (!m.tool_call_id || !open.has(m.tool_call_id)) return false
      open.delete(m.tool_call_id)
    }
  }
  return open.size === 0
}

/**
 * Give every tool call that never got a result one that says so. The loop records a round's calls
 * before it runs them and stops between call groups on Stop or the cost breaker, so a transcript
 * saved at that moment would hold calls without answers — and the next request would be invalid.
 * Nothing here re-runs anything: a write whose outcome is unknown is for the model to check, which
 * the resume note tells it.
 */
export function closeOpenCalls(messages: ChatMessage[]): number {
  const answered = new Set(messages.filter((m) => m.role === 'tool').map((m) => m.tool_call_id))
  let added = 0
  for (let i = 0; i < messages.length; i++) {
    const m = messages[i]
    if (m.role !== 'assistant' || !m.tool_calls?.length) continue
    const missing = m.tool_calls.filter((tc) => !answered.has(tc.id))
    if (!missing.length) continue
    // Right after the calls' existing results, so the pairs stay together.
    let at = i + 1
    while (at < messages.length && messages[at].role === 'tool') at++
    messages.splice(
      at,
      0,
      ...missing.map(
        (tc): ChatMessage => ({
          role: 'tool',
          tool_call_id: tc.id,
          content: JSON.stringify({
            error:
              'not executed — the run stopped before this call ran, or while it was running; its outcome is unknown. Check before repeating it.'
          })
        })
      )
    )
    added += missing.length
    i = at + missing.length - 1
  }
  return added
}

/**
 * The carried transcript for this chat (system message excluded), or null to rebuild from prose:
 * first the in-memory map, then the store — a restart empties the map, the file survives it.
 */
/**
 * Does the stored transcript end where this history ends — or where it ended before the user typed
 * more? Returns the user turns that follow the stored end (none when the histories are equal), or
 * null when the stored history is not a prefix. The trailing case is a restart in the middle of a
 * follow-up: the renderer had already persisted the new user message, the run never answered it, and
 * the transcript of the turn before is still the right memory.
 */
export function historyTail(stored: HistoryTurn[], history: HistoryTurn[]): HistoryTurn[] | null {
  const x = proseOf(stored)
  const y = proseOf(history)
  if (y.length < x.length) return null
  if (!x.every((m, i) => m.role === y[i].role && m.content === y[i].content)) return null
  const tail = y.slice(x.length)
  return tail.every((m) => m.role === 'user') ? tail : null
}

export async function takeTranscript(
  chatId: string,
  history: HistoryTurn[],
  store?: TranscriptStore
): Promise<(StoredTranscript & { trailing: HistoryTurn[] }) | null> {
  const hit = transcripts.get(chatId)
  const fromMap = hit ? historyTail(hit.historyAfter, history) : null
  if (hit && fromMap) return { ...hit, trailing: fromMap }
  if (!store) return null
  const disk = await store.load(chatId).catch(() => null)
  if (!disk || !Array.isArray(disk.messages) || !Array.isArray(disk.historyAfter)) return null
  const trailing = historyTail(disk.historyAfter, history)
  if (!trailing) return null
  if (!wellPaired(disk.messages)) {
    aiLog(`stored transcript of chat ${chatId} has unpaired tool calls — rebuilding from prose`)
    return null
  }
  transcripts.set(chatId, disk)
  return { ...disk, trailing }
}

/**
 * Fit a transcript under TRANSCRIPT_MAX_BYTES without ever cutting JSON: first the stubs compaction
 * already knows (old tool results, screenshots, attachments), then the OLDEST complete rounds — an
 * assistant call message with its results and whatever the loop interjected before the next round.
 * The task statement, the last round and the final answer stay. Returns null when even that does not
 * fit (a single round over the limit): then nothing is written and the old file stands.
 */
export function boundTranscript(
  messages: ChatMessage[],
  maxBytes: number,
  plan: ChatPlan | null
): ChatMessage[] | null {
  const bytes = (ms: ChatMessage[]): number => Buffer.byteLength(JSON.stringify(ms), 'utf8')
  const out = messages.map((m) => ({ ...m }))
  if (bytes(out) <= maxBytes) return out
  compactMessages(out, KEEP_ROUNDS)
  // Only tool-call GROUPS are evicted — the assistant's call message and its results. Prose stays:
  // a user instruction given between rounds is a constraint, not bulk, and so
  // do the loop's notes and every earlier answer.
  const groupStarts = (): number[] =>
    out.map((m, i) => (m.role === 'assistant' && m.tool_calls?.length ? i : -1)).filter((i) => i >= 0)
  let lostPlan = false
  while (bytes(out) > maxBytes) {
    const starts = groupStarts()
    if (starts.length < 2) return null // never drop the last group
    const from = starts[0]
    let to = from + 1
    while (to < out.length && out[to].role === 'tool') to++
    const names = new Map<string, string>()
    for (const m of out)
      if (m.role === 'assistant' && m.tool_calls)
        for (const tc of m.tool_calls) names.set(tc.id, tc.function.name)
    const latest = latestPlanResult(out, names)
    if (latest && out.indexOf(latest) >= from && out.indexOf(latest) < to) lostPlan = true
    out.splice(from, to - from)
  }
  if (lostPlan && plan) {
    // The checklist went with its round; put the accepted revision back where the model reads last.
    const lastAssistant = out.length - 1
    const note: ChatMessage = {
      role: 'user',
      content: `Current plan (carried over):\n${formatPlanForModel(plan)}`
    }
    if (out[lastAssistant]?.role === 'assistant' && !out[lastAssistant].tool_calls)
      out.splice(lastAssistant, 0, note)
    else out.push(note)
  }
  return out
}

export async function keepTranscript(
  chatId: string,
  turnId: string,
  historyBefore: HistoryTurn[],
  userText: string,
  finalText: string,
  messages: ChatMessage[],
  plan: ChatPlan | null,
  records: Pick<ToolCtx, 'inspected' | 'scored' | 'activeDb'>,
  store?: TranscriptStore
): Promise<void> {
  // What the renderer's history will be on the next turn: main persists the assistant answer
  // (ipc/chat.ts) and the renderer the user's message, so the next `history` is this exactly —
  // `sameHistory` tolerates the empty assistant turn either way.
  // Only what matching reads (role, content): the renderer's history objects may carry traces and
  // attachment metadata, which would bloat the record and count against the backend's limit.
  const historyAfter: HistoryTurn[] = [
    ...historyBefore.map((m) => ({ role: m.role, content: m.content })),
    { role: 'user', content: userText },
    { role: 'assistant', content: finalText }
  ]
  // Drop the system message: it is rebuilt per turn (active model, skills, web-search state).
  const body = messages.filter((m) => m.role !== 'system')
  // The run's records of opened datasets and scored indicators go with it, so the next turn starts from them.
  const kept = {
    inspected: inspectedForTranscript(records.inspected, records.activeDb),
    scored: scoredForTranscript(records.scored, records.activeDb)
  }
  const record: StoredTranscript = { turnId, historyAfter, messages: body, ...kept }
  transcripts.set(chatId, record)
  if (transcripts.size > MAX_TRANSCRIPTS) {
    const oldest = transcripts.keys().next().value
    if (oldest !== undefined) transcripts.delete(oldest)
  }
  if (!store) return
  // The backend measures the WHOLE record (turn id, history, messages, its own fields), so the
  // messages get what is left after the rest, with a margin for the wire format.
  const overhead =
    Buffer.byteLength(JSON.stringify({ turn_id: turnId, history_after: historyAfter, ...kept }), 'utf8') +
    4096
  const bounded = boundTranscript(body, Math.max(0, TRANSCRIPT_MAX_BYTES - overhead), plan)
  if (!bounded) {
    aiLog(
      `transcript of chat ${chatId} does not fit ${TRANSCRIPT_MAX_BYTES} bytes even as rounds — not written`
    )
    return
  }
  try {
    await store.save(chatId, { turnId, historyAfter, messages: bounded, ...kept })
  } catch (e) {
    // Said, not swallowed — but never fatal: the memory map still has it for this process.
    aiLog(`transcript of chat ${chatId} could not be written: ${e instanceof Error ? e.message : String(e)}`)
  }
}

/** Forget a chat's transcript (chat deleted, or the model/project it belonged to changed). */
export function forgetTranscript(chatId?: string): void {
  if (chatId === undefined) transcripts.clear()
  else transcripts.delete(chatId)
}
