/**
 * The direct-Mistral transport: Chat Completions (`POST /v1/chat/completions`) for everything with tools, and
 * — for a request that asks for web search without function tools, which is what a research leg sends — the
 * Conversations API (mistralSearch.ts), the only surface where Mistral runs its built-in web search.
 *
 * The seams to know about:
 *  - **The EU endpoint**: Chat Completions goes to `api.eu.mistral.ai`, served from the EU and EFTA; every
 *    model in the catalogue answers there. Only the research legs' web search goes to the global endpoint,
 *    which has the Conversations API the EU one lacks (mistralWire.ts).
 *  - **Thinking arrives as content parts**: a reasoning model streams `content` as a list of
 *    `{type: 'thinking', thinking: [{type: 'text', text}]}` parts, then plain text (as a string or a `text`
 *    part). Only the length of the thinking travels on (StreamEvent 'reasoning'). It is not sent back with a
 *    tool round: Mistral takes a round without it (measured on Large 4, GLM 5.4 and DeepSeek, 2026-12-03),
 *    and reasoning goes back only where a measurement showed it pays (openrouter.ts, REPLAYED_FORMATS).
 *    Measured here on 2026-12-05, although Mistral's and Z.ai's docs advise sending it back: the same
 *    modelling task, four runs per side, thinking of the turn's earlier rounds sent back or not. GLM 5.3:
 *    +11 % cost per run and a round more; its cache serves the thinking sent back. Large 4: +18 % cost and
 *    two rounds fewer; its cache stops where the previous request ended, so each round's thinking is billed
 *    once at the full input price. Every run finished, and the results did not differ beyond the datasets chosen. A
 *    longer, harder task may show the quality gain the vendors describe; this one did not.
 *  - **Tool calls**: Large 4 sends each call whole in one chunk, the hosted GLM and DeepSeek models stream
 *    the arguments in pieces under the call's `index`, with an empty `name` after the first piece. Both are
 *    assembled here; a new call id under an index already taken starts a new call rather than gluing two.
 *  - **Cost is synthesized**: usage reports tokens only (cached prompt tokens included), so the cost is priced
 *    against the catalogue's list prices (directModels.ts), with the EU endpoint's 10 % on top, and marked
 *    `estimated`, as on the other direct providers.
 *  - **No `prompt_cache_key`**: Mistral caches a repeated prefix on its own; the conversation's routing key
 *    sent as that hint showed no reliable gain when measured (the note on Mistral Large 4 in models.ts), so the
 *    request carries none.
 *  - **No privacy flag exists per request**: zero retention is an agreement on the organisation, and models
 *    in Public Preview stay outside it (PRIVACY.md).
 *
 * Verified against docs.mistral.ai and live requests on 2026-12-03 (model ids, effort levels, stream format,
 * error bodies, PDFs as `document_url`).
 */
import { clampMaxTokens } from '../../../shared/aiDefaults'
import { MISTRAL_EU_PRICE_FACTOR } from '../directModels'
import { logUnsendableArguments, sendableArguments } from '../toolArguments'
import { searchNote } from './searchNote'
import type { AccumTool, ChatMessage, ChatTransport, StreamChatOpts, StreamEvent } from './types'
import {
  buildSearchRequest,
  createSearchState,
  interpretSearch,
  searchEvents,
  type SearchState
} from './mistralSearch'
import {
  contentText,
  MISTRAL_EU_URL,
  MISTRAL_GLOBAL_URL,
  mistralUsage,
  RETRYABLE,
  streamError,
  translateStatus,
  userContent
} from './mistralWire'

/**
 * Our transcript as Chat Completions messages. The system prompts become ONE leading system message (a
 * writer's prompt may come in cacheable parts); assistant rounds go back as their text and calls, their web
 * lookups named ahead of the text (searchNote.ts); tool arguments that are not a JSON object go out as `{}`.
 */
export function toMistralMessages(messages: ChatMessage[]): Array<Record<string, unknown>> {
  const system = messages
    .filter((m) => m.role === 'system')
    .map((m) => contentText(m.content))
    .filter(Boolean)
    .join('\n\n')
  const out: Array<Record<string, unknown>> = system ? [{ role: 'system', content: system }] : []
  for (const m of messages) {
    if (m.role === 'system') continue
    if (m.role === 'tool') {
      out.push({ role: 'tool', tool_call_id: m.tool_call_id ?? '', content: contentText(m.content) })
      continue
    }
    if (m.role === 'assistant') {
      const text = [searchNote(m.web), contentText(m.content)].filter(Boolean).join('\n\n')
      const calls = (m.tool_calls ?? []).map((tc) => ({
        id: tc.id,
        type: 'function',
        function: { name: tc.function.name, arguments: sendableArguments(tc.function.arguments) }
      }))
      out.push({ role: 'assistant', content: text, ...(calls.length ? { tool_calls: calls } : {}) })
      continue
    }
    out.push({ role: 'user', content: userContent(m.content) })
  }
  return out
}

interface ChatState {
  model: string
  sentProvider: boolean
  finishReason?: string
  /** The reply ended on `finish_reason: "error"`: not a finished reply, whatever arrived before it. */
  failed: boolean
  /** The calls in the order they began; `slots` says which one a streamed `index` continues. */
  calls: AccumTool[]
  slots: Map<number, number>
}

export interface MistralState {
  wire: 'chat' | 'search'
  chat: ChatState
  search: SearchState
}

/** Count the thinking in one content part, or return its text. */
function readPart(part: unknown, events: StreamEvent[]): void {
  if (!part || typeof part !== 'object') return
  const p = part as { type?: unknown; text?: unknown; thinking?: unknown }
  if (p.type === 'text' && typeof p.text === 'string' && p.text) events.push({ type: 'delta', text: p.text })
  else if (p.type === 'thinking' && Array.isArray(p.thinking)) {
    const chars = p.thinking.reduce(
      (n: number, t: unknown) =>
        n + (typeof (t as { text?: unknown })?.text === 'string' ? (t as { text: string }).text.length : 0),
      0
    )
    if (chars) events.push({ type: 'reasoning', chars })
  }
}

function interpretChat(parsed: any, state: ChatState): StreamEvent[] {
  const events: StreamEvent[] = []
  if (parsed?.object === 'error' || (parsed?.message && !parsed?.choices && !parsed?.usage))
    throw streamError(parsed, 'Mistral reported an error mid-stream.')
  if (!state.sentProvider) {
    state.sentProvider = true
    events.push({ type: 'provider', name: 'Mistral' })
  }
  const choice = parsed?.choices?.[0]
  const delta = choice?.delta
  if (typeof delta?.content === 'string') {
    if (delta.content) events.push({ type: 'delta', text: delta.content })
  } else if (Array.isArray(delta?.content)) for (const part of delta.content) readPart(part, events)
  for (const tc of delta?.tool_calls ?? []) {
    const index = typeof tc?.index === 'number' ? tc.index : state.calls.length
    let at = state.slots.get(index)
    if (at !== undefined && tc.id && state.calls[at].id && tc.id !== state.calls[at].id) at = undefined
    if (at === undefined) {
      at = state.calls.push({ id: '', name: '', arguments: '' }) - 1
      state.slots.set(index, at)
    }
    const slot = state.calls[at]
    if (tc.id) slot.id = String(tc.id)
    if (tc.function?.name) slot.name += String(tc.function.name)
    if (typeof tc.function?.arguments === 'string') slot.arguments += tc.function.arguments
  }
  // A generation that failed on Mistral's side ends with `error` as its reason. It is not a finished reply:
  // no finish is stated, `completed` says no, and the engine raises the cut-off error (or sends the request
  // again while nothing has reached the caller), so calls it streamed are never run. Its usage, on the
  // same chunk, is still booked below.
  if (choice?.finish_reason === 'error') state.failed = true
  else if (
    state.finishReason === undefined &&
    typeof choice?.finish_reason === 'string' &&
    choice.finish_reason
  ) {
    // `model_length`: the model's own context ran out mid-reply — a cut-off reply like `length`.
    const reason: string = choice.finish_reason === 'model_length' ? 'length' : choice.finish_reason
    state.finishReason = reason
    events.push({ type: 'finish', reason })
  }
  const u = parsed?.usage
  if (u)
    events.push(
      mistralUsage(state.model, {
        prompt: u.prompt_tokens,
        cached: u.prompt_tokens_details?.cached_tokens,
        completion: u.completion_tokens,
        endpoint: 'eu'
      })
    )
  return events
}

/** A research leg's web search goes to the global endpoint (Conversations); everything else to the EU one. */
const searchesGlobally = (opts: StreamChatOpts): boolean => !!opts.webSearch && !opts.tools?.length

export const mistralTransport: ChatTransport<MistralState> = {
  name: 'mistral',
  unreachable: 'Mistral unreachable — check your internet connection.',
  translateStatus,
  retryable: (status) => RETRYABLE.has(status),
  // The EU endpoint bills the list price plus its share; the global one, the list price (mistralUsage).
  listPriceFactor: (opts) => (searchesGlobally(opts) ? 1 : MISTRAL_EU_PRICE_FACTOR),

  buildRequest(opts: StreamChatOpts, key: string) {
    const headers = { Authorization: `Bearer ${key}`, 'Content-Type': 'application/json' }
    if (searchesGlobally(opts))
      return { url: `${MISTRAL_GLOBAL_URL}/conversations`, headers, body: buildSearchRequest(opts) }
    // Chat Completions has no web search: a request with tools that asks for it goes without (the chat
    // offers its research tools instead, PROVIDER_CAPS.mistral.searchBesideTools).
    const tools = (opts.tools ?? []).map((t) => ({ type: 'function', function: t.function }))
    const body = JSON.stringify({
      model: opts.model,
      messages: toMistralMessages(opts.messages),
      stream: true,
      max_tokens: clampMaxTokens(opts.maxTokens),
      ...(opts.temperature != null ? { temperature: opts.temperature } : {}),
      ...(opts.reasoningEffort ? { reasoning_effort: opts.reasoningEffort } : {}),
      ...(tools.length ? { tools } : {})
    })
    return { url: `${MISTRAL_EU_URL}/chat/completions`, headers, body }
  },

  createState: (opts) => ({
    wire: opts.webSearch && !opts.tools?.length ? 'search' : 'chat',
    chat: { model: opts.model, sentProvider: false, failed: false, calls: [], slots: new Map() },
    search: createSearchState(opts.model)
  }),

  interpret(raw: unknown, state: MistralState): StreamEvent[] {
    return state.wire === 'search' ? interpretSearch(raw, state.search) : interpretChat(raw, state.chat)
  },

  // Chat Completions ends with `[DONE]`, and its last chunk states the finish reason — unless that reason is
  // `error`; a conversation ends with `conversation.response.done`.
  completed: (state, sawDone) =>
    state.wire === 'search'
      ? state.search.done
      : !state.chat.failed && (sawDone || state.chat.finishReason !== undefined),

  finish(state: MistralState): StreamEvent[] {
    if (state.wire === 'search') return searchEvents(state.search)
    const assembled = state.chat.calls.filter((c) => c.name)
    if (!assembled.length) return []
    logUnsendableArguments('Mistral', assembled)
    return [{ type: 'tool_calls', calls: assembled }]
  }
}
