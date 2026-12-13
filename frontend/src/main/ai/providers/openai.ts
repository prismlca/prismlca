/**
 * The direct-OpenAI transport, speaking the **Responses API** (`POST /v1/responses`) — deliberately
 * not Chat Completions: OpenAI concentrates its capabilities there, and it is the only surface with
 * the native `web_search` tool, which is what keeps PrismLCA's web research working when OpenRouter's
 * server tools are out of reach. One API surface for everything OpenAI.
 *
 * The seams to know about, all consequences of leaving OpenRouter's conveniences behind:
 *  - **Stateless by choice**: every request sends the full transcript with `store: false` — OpenAI
 *    keeps no response object (the 30-day abuse retention window still applies; per-request ZDR does
 *    not exist here, which is why the Settings privacy switch is inert under this provider).
 *  - **Cost is synthesized, not reported**: the API returns token counts only, and there is no
 *    pricing endpoint. `finishUsage` prices the tokens — uncached, written to the cache, read from it,
 *    output — against the catalogue's hand-maintained list prices (directModels.ts) plus the per-call
 *    web-search fee, and marks the figure `estimated`. The cost breaker, the ledger and the per-message
 *    cost all keep working off that one field.
 *  - **429 is two different things**: `insufficient_quota` arrives as HTTP 429 but is a hard
 *    out-of-credits condition — mapped to 'credits' and never retried; a plain 429 stays 'rate_limit'.
 *  - Reasoning summaries are NOT requested (they need per-org verification on some models and would
 *    400 for everyone else), so the 'reasoning' StreamEvent is rare here — the renderer treats it as
 *    optional. Revisit when a safe probe exists.
 *
 * Verified against developers.openai.com on 2026-08-30 (model ids, prices, parameter names). The
 * live smoke before release re-checks them — this file is where stale training knowledge would hide.
 */
import { clampMaxTokens } from '../../../shared/aiDefaults'
import {
  OPENAI_CACHE_WRITE_12H_FACTOR,
  OPENAI_CACHE_WRITE_FACTOR,
  OPENAI_STT_USD_PER_MINUTE,
  OPENAI_WEB_SEARCH_USD_PER_CALL,
  priceFor
} from '../directModels'
import { getModels } from '../models'
import { TRANSCRIBE_TIMEOUT, withDeadline } from './engine'
import {
  AiProviderError,
  type AccumTool,
  type ChatMessage,
  type ChatTransport,
  type StreamChatOpts,
  type StreamEvent,
  type TranscribeOpts,
  type WebFetch,
  type WebSearch
} from './types'
import { contextOverflow } from './contextOverflow'
import { CitationMarkerFilter } from './citationMarkers'
import { searchNote } from './searchNote'
import { logUnsendableArguments, sendableArguments } from '../toolArguments'

const BASE_URL = 'https://api.openai.com/v1'

/** Responses API `max_output_tokens` ceiling of the GPT-5.6 family — a higher user setting is
 *  clamped here rather than bounced by the API. */
const MAX_OUTPUT_TOKENS = 128_000

// The per-call web-search fee lives with the other hand-maintained prices in directModels.ts.
// Counted per `web_search_call` output item and added to the synthesized cost.

function isQuota(body: string): boolean {
  return /insufficient_quota|exceeded your current quota/i.test(body)
}

function translateStatus(status: number, body: string): AiProviderError {
  let detail = ''
  let code = ''
  try {
    const err = JSON.parse(body)?.error
    detail = err?.message ?? ''
    code = typeof err?.code === 'string' ? err.code : ''
  } catch {
    /* non-JSON error body */
  }
  if (status === 401)
    return new AiProviderError(
      'OpenAI API key invalid or missing — check platform.openai.com/api-keys.',
      'auth'
    )
  if (status === 429 && isQuota(body))
    return new AiProviderError(
      'OpenAI quota exhausted — add credits under platform.openai.com → Settings → Billing.',
      'credits'
    )
  if (status === 429)
    return new AiProviderError('OpenAI rate limit reached — wait a moment and try again.', 'rate_limit')
  if (status === 400 && contextOverflow(`${code} ${detail}`))
    return new AiProviderError("Request too long for this model's context window.", 'context')
  if (status === 404)
    return new AiProviderError(
      `${detail || 'Model not found on the OpenAI API.'} — pick another model under Settings → AI.`,
      'http'
    )
  if (!status) return new AiProviderError(`OpenAI: ${detail || 'the response failed.'}`, 'http')
  return new AiProviderError(`OpenAI error (HTTP ${status})${detail ? ` — ${detail}` : ''}.`, 'http')
}

/** Rate limits and server trouble are worth a retry — EXCEPT the quota-429, which is "out of
 *  credits" wearing a rate-limit status: three backoffs against that wall is a ten-second hang
 *  ending in the same error. */
const RETRYABLE = new Set([408, 409, 429, 500, 502, 503, 504])

/** The HTTP status OpenAI answers with for the same error code, for a failure that arrives inside the
 *  stream (`response.failed`, `error`) after a 200. An unknown code stands for no status: not retried. */
const STATUS_OF: Record<string, number> = {
  rate_limit_exceeded: 429,
  insufficient_quota: 429,
  context_length_exceeded: 400,
  invalid_prompt: 400,
  server_error: 500,
  resource_unavailable: 503
}

/** A failure inside the stream, classified and given its retry verdict like a refused request. */
function streamError(
  err: { code?: unknown; message?: unknown } | undefined,
  fallback: string
): AiProviderError {
  const code = typeof err?.code === 'string' ? err.code : ''
  const status = STATUS_OF[code] ?? 0
  const body = JSON.stringify({ error: { code, message: String(err?.message || fallback) } })
  const e = translateStatus(status, body)
  e.retryable = RETRYABLE.has(status) && !isQuota(body)
  return e
}

/** Flatten message content to plain text (drops non-text parts; used for roles that carry prose). */
function contentToText(content: ChatMessage['content']): string {
  if (typeof content === 'string') return content
  if (!Array.isArray(content)) return ''
  return content
    .map((p) =>
      (p as { type?: string }).type === 'text' ? String((p as { text?: unknown }).text ?? '') : ''
    )
    .filter(Boolean)
    .join('\n')
}

/** One chat-shape content part → Responses input part. Text, images (the screenshot tool) and files
 *  (attached PDFs) are the parts the app produces; `cache_control` markers never appear here because
 *  no OpenAI entry sets `explicitCache`. Anything unknown returns null and is dropped — which is why
 *  a new part type has to be added HERE as well as at its source, or it vanishes without an error. */
function partToResponses(p: Record<string, unknown>): Record<string, unknown> | null {
  if (p.type === 'text') return { type: 'input_text', text: String(p.text ?? '') }
  if (p.type === 'image_url') {
    const url = (p.image_url as { url?: string } | undefined)?.url
    return url ? { type: 'input_image', image_url: url } : null
  }
  if (p.type === 'file') {
    // The Responses API takes an attached document as a base64 data URL plus its name; the chat
    // shape we carry internally nests both under `file` (see ai/attachments.ts).
    const file = p.file as { filename?: string; file_data?: string } | undefined
    return file?.file_data
      ? { type: 'input_file', filename: file.filename ?? 'attachment.pdf', file_data: file.file_data }
      : null
  }
  return null
}

/**
 * Our OpenAI-chat-shaped transcript → Responses `input` items.
 *
 * The mapping is mechanical but load-bearing: assistant tool calls become `function_call` items and
 * tool results `function_call_output` items keyed by the SAME call_id, or the model loses the thread
 * of its own work on the very next round.
 *
 * A system message becomes a `developer` message where it stands — never top-level `instructions`.
 * From GPT-6.2 on, the API puts `instructions` AFTER the input and bills them at the uncached rate on
 * every request, cache hit or not: the whole system prompt, paid in full each round, and read by the
 * model after the conversation instead of before it. Leading developer messages are part of the cached
 * prefix (the end of that first group is one of the places a later request can match up to), and they
 * come first as on every other provider. A system message later in a transcript stays where it is, so
 * adding one only ever appends and the prefix before it is still read from the cache.
 */
export function toResponsesInput(messages: ChatMessage[]): { input: unknown[] } {
  const input: unknown[] = []
  for (const m of messages) {
    if (m.role === 'system') {
      const text = contentToText(m.content)
      if (text) input.push({ role: 'developer', content: [{ type: 'input_text', text }] })
      continue
    }
    if (m.role === 'tool') {
      input.push({
        type: 'function_call_output',
        call_id: m.tool_call_id ?? '',
        output: contentToText(m.content)
      })
      continue
    }
    if (m.role === 'assistant') {
      // The reply's web searches do not go back as items: named ahead of its text instead (searchNote.ts).
      const text = [searchNote(m.web), contentToText(m.content)].filter(Boolean).join('\n\n')
      if (text) input.push({ role: 'assistant', content: text })
      for (const tc of m.tool_calls ?? []) {
        input.push({
          type: 'function_call',
          call_id: tc.id,
          name: tc.function.name,
          // Not a JSON object (cut off on the way) → `{}`: one such string gets the request refused.
          arguments: sendableArguments(tc.function.arguments)
        })
      }
      continue
    }
    // user — parts arrays carry vision input (the canvas screenshot), everything else is a string.
    if (Array.isArray(m.content)) {
      const parts = m.content.map(partToResponses).filter((p): p is Record<string, unknown> => !!p)
      input.push({ role: 'user', content: parts })
    } else {
      input.push({ role: 'user', content: m.content ?? '' })
    }
  }
  return { input }
}

interface OaiState {
  model: string
  sentProvider: boolean
  finishReason?: string
  /** Function calls in progress, keyed by output_index (arguments stream as deltas). */
  calls: Record<number, AccumTool>
  /** Paid web_search invocations, counted into the synthesized cost. */
  webSearches: number
  /** The same calls by what they did (`lookupKind`), reported as the usage's `server_tool_use`. */
  lookups: Record<string, number>
  /** What those searches looked for, and the pages they returned. */
  searched: WebSearch[]
  /** The pages the reply opened (`open_page`), by address. */
  opened: WebFetch[]
  /** Drops the raw citation markers a model leaves in text it writes between tool calls. */
  markers: CitationMarkerFilter
}

/**
 * A `web_search_call`'s search, from its `action`: the search text (`query`, or a `queries` list), and
 * the pages it returned (`sources`, which the request asks for; addresses only, no titles). Opening a page
 * or finding text in one is no search and is left out; the counter prices every call all the same.
 */
function searchOf(action: unknown): WebSearch | null {
  if (!action || typeof action !== 'object') return null
  const a = action as { type?: unknown; query?: unknown; queries?: unknown; sources?: unknown }
  if (a.type !== 'search') return null
  const texts = [a.query, ...(Array.isArray(a.queries) ? a.queries : [])].filter(
    (q): q is string => typeof q === 'string' && !!q.trim()
  )
  const query = [...new Set(texts.map((q) => q.trim()))].join(' / ')
  const sources = Array.isArray(a.sources)
    ? a.sources
        .map((x) => (x && typeof x === 'object' ? (x as { url?: unknown }).url : null))
        .filter((u): u is string => typeof u === 'string' && !!u)
        .map((url) => ({ url }))
    : null
  return { ...(query ? { query } : {}), ...(sources ? { results: sources } : {}) }
}

/**
 * The `server_tool_use` counter a `web_search_call` goes under, by its `action`: a search, a page opened, or
 * text found in an opened page. Each is a lookup after which the model reads the conversation again.
 */
function lookupKind(action: unknown): string {
  const type = action && typeof action === 'object' ? (action as { type?: unknown }).type : undefined
  if (type === 'open_page') return 'web_fetch_requests'
  if (type === 'find_in_page') return 'find_in_page_requests'
  return 'web_search_requests'
}

/** The reply's lookups as `server_tool_use` counts, or null when it ran none. A call whose done item never
 *  came is counted as a search, so the counts cover every call the fee covers. */
function lookupCounts(state: OaiState): Record<string, number> | null {
  const counts = { ...state.lookups }
  const named = Object.values(counts).reduce((a, n) => a + n, 0)
  if (state.webSearches > named)
    counts.web_search_requests = (counts.web_search_requests ?? 0) + state.webSearches - named
  return Object.keys(counts).length ? counts : null
}

/** A text event for what the marker filter let through — none for an empty piece. */
function pushText(events: StreamEvent[], text: string): void {
  if (text) events.push({ type: 'delta', text })
}

/** Price the reported tokens against the catalogue's list prices (directModels.ts, `priceOn`). */
function finishUsage(state: OaiState, response: any): StreamEvent {
  const u = response?.usage ?? {}
  const prompt: number | undefined = u.input_tokens
  const cached: number = u.input_tokens_details?.cached_tokens ?? 0
  // Tokens written into the cache are billed at the write rate INSTEAD of the input price, by lifetime:
  // the 30-minute one, which is all PrismLCA asks for, and a 12-hour one priced as what it is.
  const written: number = u.input_tokens_details?.cache_write_tokens ?? 0
  const longLived: number = Math.min(
    written,
    u.input_tokens_details?.cache_write_tokens_details?.ttl_12h_tokens ?? 0
  )
  const completion: number | undefined = u.output_tokens
  const entry = getModels().find((m) => m.id === state.model && m.provider === 'openai')
  // Above 272K input tokens the whole request costs the long-prompt prices. A reply that searched reports
  // more than it was sent — what it read after its lookups, and with many lookups repeated passes: 13
  // searches on a prompt of 5k tokens reported 243k input tokens, 195k of them from the cache — and may be
  // placed in the band too early: too high rather than too low. Its lookups go with the figures, so the
  // agent knows the figure is no size.
  const pricing = entry && typeof prompt === 'number' ? priceFor(entry, prompt) : undefined
  let cost: number | undefined
  if (pricing && typeof prompt === 'number' && typeof completion === 'number') {
    cost =
      (Math.max(0, prompt - cached - written) * pricing.input +
        (written - longLived) * pricing.input * OPENAI_CACHE_WRITE_FACTOR +
        longLived * pricing.input * OPENAI_CACHE_WRITE_12H_FACTOR +
        cached * pricing.cachedInput +
        completion * pricing.output) /
        1e6 +
      state.webSearches * OPENAI_WEB_SEARCH_USD_PER_CALL
  }
  const lookups = lookupCounts(state)
  return {
    type: 'usage',
    usage: {
      ...(cost != null ? { cost, estimated: true } : {}),
      prompt_tokens: prompt,
      completion_tokens: completion,
      prompt_tokens_details: { cached_tokens: cached },
      ...(lookups ? { server_tool_use: lookups } : {})
    }
  }
}

export const openaiTransport: ChatTransport<OaiState> = {
  name: 'openai',
  unreachable: 'OpenAI unreachable — check your internet connection.',
  translateStatus,
  retryable: (status, body) => RETRYABLE.has(status) && !(status === 429 && isQuota(body)),

  buildRequest(opts: StreamChatOpts, key: string) {
    const { input } = toResponsesInput(opts.messages)
    // Responses tool specs are FLAT (name/description/parameters at the top level), unlike the
    // chat-completions nesting our ToolSpec mirrors. web_search is a server-side tool like
    // OpenRouter's — the model decides, the provider executes, the answer arrives in the same turn.
    const tools: unknown[] = (opts.tools ?? []).map((t) => ({
      type: 'function',
      name: t.function.name,
      description: t.function.description,
      parameters: t.function.parameters
    }))
    if (opts.webSearch)
      tools.push({
        type: 'web_search',
        // Only the allow list is sent (up to 100 hosts). The tool has no block list, so the figure check's
        // excluded hosts (webSearchExcluded) are dropped here.
        ...(opts.webDomains?.length ? { filters: { allowed_domains: opts.webDomains } } : {})
      })

    const body = JSON.stringify({
      model: opts.model,
      input,
      stream: true,
      store: false,
      max_output_tokens: Math.min(clampMaxTokens(opts.maxTokens), MAX_OUTPUT_TOKENS),
      ...(opts.temperature != null ? { temperature: opts.temperature } : {}),
      ...(opts.reasoningEffort ? { reasoning: { effort: opts.reasoningEffort } } : {}),
      ...(tools.length ? { tools } : {}),
      // The pages each search returned, which the API leaves out of a web_search_call unless asked: the
      // chat lists them, and a later turn names them ahead of the reply's text (searchNote.ts).
      ...(opts.webSearch ? { include: ['web_search_call.action.sources'] } : {}),
      // The per-reply ceiling on web lookups: OpenAI's cap on built-in tool calls, and web_search is the
      // only built-in tool we attach. Each lookup re-runs the conversation, so this bounds the cost.
      ...(opts.webSearch && opts.webLookupsCap && opts.webLookupsCap > 0
        ? { max_tool_calls: opts.webLookupsCap }
        : {})
    })
    return {
      url: `${BASE_URL}/responses`,
      headers: { Authorization: `Bearer ${key}`, 'Content-Type': 'application/json' },
      body
    }
  },

  createState: (opts) => ({
    model: opts.model,
    sentProvider: false,
    calls: {},
    webSearches: 0,
    lookups: {},
    searched: [],
    opened: [],
    markers: new CitationMarkerFilter()
  }),

  interpret(raw: unknown, state: OaiState): StreamEvent[] {
    const parsed = raw as any
    const events: StreamEvent[] = []
    switch (parsed?.type) {
      case 'response.created':
        // No routing here — but the chat trace and the stored message still say who answered.
        if (!state.sentProvider) {
          state.sentProvider = true
          events.push({ type: 'provider', name: 'OpenAI' })
        }
        break
      case 'response.output_text.delta':
        if (typeof parsed.delta === 'string' && parsed.delta)
          pushText(events, state.markers.push(parsed.delta))
        break
      case 'response.output_text.done':
        pushText(events, state.markers.flush())
        break
      // A page the server-side web_search cited, one event per citation. URL and title only — the
      // Responses API carries no excerpt, unlike OpenRouter's Exa engine.
      case 'response.output_text.annotation.added': {
        const a = parsed.annotation
        if (a?.type === 'url_citation' && typeof a.url === 'string' && a.url)
          events.push({
            type: 'citations',
            citations: [{ url: a.url, ...(typeof a.title === 'string' && a.title ? { title: a.title } : {}) }]
          })
        break
      }
      // Only present when reasoning summaries are requested (they are not, see the header) — handled
      // anyway so a future opt-in starts ticking without touching the interpreter.
      case 'response.reasoning_summary_text.delta':
      case 'response.reasoning_text.delta':
        if (typeof parsed.delta === 'string' && parsed.delta.length)
          events.push({ type: 'reasoning', chars: parsed.delta.length })
        break
      case 'response.output_item.added': {
        const item = parsed.item
        if (item?.type === 'function_call') {
          state.calls[parsed.output_index ?? Object.keys(state.calls).length] = {
            id: String(item.call_id ?? ''),
            name: String(item.name ?? ''),
            arguments: String(item.arguments ?? '')
          }
        } else if (item?.type === 'web_search_call') {
          state.webSearches += 1
        }
        break
      }
      case 'response.function_call_arguments.delta': {
        const slot = state.calls[parsed.output_index]
        if (slot && typeof parsed.delta === 'string') slot.arguments += parsed.delta
        break
      }
      case 'response.output_item.done': {
        // The done item is authoritative — overwrite whatever the deltas assembled.
        const item = parsed.item
        if (item?.type === 'function_call' && typeof parsed.output_index === 'number') {
          state.calls[parsed.output_index] = {
            id: String(item.call_id ?? ''),
            name: String(item.name ?? ''),
            arguments: String(item.arguments ?? '')
          }
        } else if (item?.type === 'web_search_call') {
          const kind = lookupKind(item.action)
          state.lookups[kind] = (state.lookups[kind] ?? 0) + 1
          const searched = searchOf(item.action)
          if (searched) state.searched.push(searched)
          const url = kind === 'web_fetch_requests' ? (item.action as { url?: unknown }).url : undefined
          if (typeof url === 'string' && url) state.opened.push({ url })
        }
        break
      }
      case 'response.completed': {
        pushText(events, state.markers.flush())
        state.finishReason = Object.values(state.calls).some((c) => c.name) ? 'tool_calls' : 'stop'
        events.push({ type: 'finish', reason: state.finishReason })
        events.push(finishUsage(state, parsed.response))
        break
      }
      case 'response.incomplete': {
        pushText(events, state.markers.flush())
        const why = parsed.response?.incomplete_details?.reason
        state.finishReason = why === 'max_output_tokens' ? 'length' : String(why || 'incomplete')
        events.push({ type: 'finish', reason: state.finishReason })
        events.push(finishUsage(state, parsed.response))
        break
      }
      case 'response.failed':
        throw streamError(parsed.response?.error, 'OpenAI reported the response as failed.')
      case 'error':
        throw streamError(parsed, 'OpenAI stream error.')
    }
    return events
  },

  // `response.completed` / `response.incomplete` set the finish reason; without either the reply was cut.
  completed: (state) => state.finishReason !== undefined,

  finish(state: OaiState): StreamEvent[] {
    const assembled = Object.keys(state.calls)
      .map(Number)
      .sort((a, b) => a - b)
      .map((i) => state.calls[i])
      .filter((c) => c.name)
    logUnsendableArguments('OpenAI', assembled)
    return [
      ...(state.searched.length ? [{ type: 'web_searches' as const, searches: state.searched }] : []),
      ...(state.opened.length ? [{ type: 'web_fetches' as const, fetches: state.opened }] : []),
      ...(assembled.length ? [{ type: 'tool_calls' as const, calls: assembled }] : [])
    ]
  }
}

/** Recorded-audio transcription model (developers.openai.com/api/docs/models, 2026-08-30: the
 *  recommended file-transcription model; whisper-1 and the gpt-4o pair are legacy for new builds). */
export const OPENAI_STT_MODEL = 'gpt-transcribe'

/**
 * Transcribe an audio recording via OpenAI's /audio/transcriptions — a genuinely different wire
 * format from OpenRouter's: multipart with a named file (the extension is how the format is
 * detected), not JSON+base64. Cost: the model bills per MINUTE of audio; the response's usage
 * reports the duration in seconds when it reports anything, and without it the call is booked
 * without a cost figure rather than with an invented one.
 */
export async function transcribeOpenAi(
  opts: TranscribeOpts,
  key: string
): Promise<{ text: string; cost?: number; model: string }> {
  const fd = new FormData()
  fd.append('file', new Blob([Buffer.from(opts.data, 'base64')]), `audio.${opts.format}`)
  fd.append('model', OPENAI_STT_MODEL)
  if (opts.language) fd.append('language', opts.language)
  let res: Response
  try {
    // No Content-Type header: fetch writes the multipart boundary itself.
    res = await fetch(`${BASE_URL}/audio/transcriptions`, {
      method: 'POST',
      headers: { Authorization: `Bearer ${key}` },
      body: fd,
      signal: withDeadline(opts.signal)
    })
  } catch (e) {
    if ((e as Error)?.name === 'TimeoutError') throw new AiProviderError(TRANSCRIBE_TIMEOUT, 'stalled')
    if ((e as Error)?.name === 'AbortError') throw new AiProviderError('Canceled.', 'aborted')
    throw new AiProviderError('OpenAI unreachable — check your internet connection.', 'network')
  }
  if (!res.ok) {
    const text = await res.text().catch(() => '')
    throw translateStatus(res.status, text)
  }
  const json = (await res.json()) as {
    text?: string
    usage?: { type?: string; seconds?: number }
  }
  const seconds = json.usage?.type === 'duration' ? json.usage.seconds : undefined
  const cost = typeof seconds === 'number' ? (seconds / 60) * OPENAI_STT_USD_PER_MINUTE : undefined
  return { text: (json.text ?? '').trim(), cost, model: OPENAI_STT_MODEL }
}
