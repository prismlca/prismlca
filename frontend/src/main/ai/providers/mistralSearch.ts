/**
 * Mistral's web search, which runs only in its Conversations API (`POST /v1/conversations`) as the built-in
 * `web_search` tool: the request a research leg sends (web search, no function tools) and how its event
 * stream becomes StreamEvents. The transport switches to it per request (mistral.ts), and sends it to Mistral's
 * global endpoint: the EU endpoint every other request goes to has no Conversations API.
 *
 * The seams to know about, measured on 2026-12-03 with Large 4 and GLM 5.3 (the only two models the search
 * takes; the others answer code 3004):
 *  - **Nothing is stored**: `store: false`, so Mistral keeps no conversation to continue. Zero retention,
 *    where an organisation has it, does not cover this API (PRIVACY.md).
 *  - **The searches are named**: `tool.execution.*` events carry each lookup — `web_search` with its query and
 *    the pages it returned, `open_url` with the page it read — so the chat lists them as on Anthropic and
 *    OpenAI. The reply cites by writing the address into its text; no citation events arrived, but the
 *    documented `tool_reference` part is read when one does.
 *  - **Cost**: `usage.connectors.web_search` counts the billed lookups (a page read counts as one), and
 *    `connector_tokens`, when present, what they read. Large 4 reports them, GLM 5.3 did not.
 *  - **No per-request cap and no domain filter**: an allow list goes to the model as instructions, as on
 *    Google (domainHint.ts).
 *  - The stream ends with `conversation.response.done`; there is no `[DONE]` line.
 */
import { clampMaxTokens } from '../../../shared/aiDefaults'
import { withDomainHint } from './domainHint'
import type { Citation, ChatMessage, StreamChatOpts, StreamEvent, WebFetch, WebSearch } from './types'
import { contentText, mistralUsage, streamError, userContent } from './mistralWire'

export interface SearchState {
  model: string
  done: boolean
  /** The reply's text so far: a returned page whose address it contains counts as cited. */
  text: string
  /** Lookups in the order they began, by execution id. */
  runs: Map<string, { kind: string; args: string }>
  searches: WebSearch[]
  fetches: WebFetch[]
  /** Pages the reply referenced through `tool_reference` parts. */
  referenced: Citation[]
}

export const createSearchState = (model: string): SearchState => ({
  model,
  done: false,
  text: '',
  runs: new Map(),
  searches: [],
  fetches: [],
  referenced: []
})

/**
 * The request: system prompts as `instructions` (with the allow list, if any, as a hint), the rest as
 * `inputs`. Only system, user and assistant turns occur here — a request with function tools never takes this
 * path — so a tool round, should one appear, goes as its text alone.
 */
export function buildSearchRequest(opts: StreamChatOpts): string {
  const system = opts.messages
    .filter((m) => m.role === 'system')
    .map((m) => contentText(m.content))
    .filter(Boolean)
    .join('\n\n')
  const instructions = withDomainHint(system || undefined, opts.webDomains)
  const inputs = opts.messages
    .filter(
      (m): m is ChatMessage & { role: 'user' | 'assistant' } => m.role === 'user' || m.role === 'assistant'
    )
    .map((m) =>
      m.role === 'user'
        ? { role: 'user', content: userContent(m.content) }
        : { role: 'assistant', content: contentText(m.content) }
    )
    .filter((m) => m.role === 'user' || m.content)
  return JSON.stringify({
    model: opts.model,
    inputs,
    ...(instructions ? { instructions } : {}),
    tools: [{ type: 'web_search' }],
    store: false,
    stream: true,
    completion_args: {
      max_tokens: clampMaxTokens(opts.maxTokens),
      ...(opts.temperature != null ? { temperature: opts.temperature } : {}),
      ...(opts.reasoningEffort ? { reasoning_effort: opts.reasoningEffort } : {})
    }
  })
}

const isObj = (v: unknown): v is Record<string, unknown> => !!v && typeof v === 'object' && !Array.isArray(v)

function parseJson(text: unknown): unknown {
  if (typeof text !== 'string') return text
  try {
    return JSON.parse(text)
  } catch {
    return undefined
  }
}

/** A finished `web_search`: its query, and the pages it returned (a JSON object of results by key). */
function searchOf(args: string, result: unknown): WebSearch {
  const asked = parseJson(args)
  const query = isObj(asked) && typeof asked.query === 'string' ? asked.query.trim() : ''
  const found = parseJson(result)
  const results = isObj(found)
    ? Object.values(found)
        .filter((r): r is Record<string, unknown> => isObj(r) && typeof r.url === 'string' && !!r.url)
        .map((r) => ({
          url: String(r.url),
          ...(typeof r.title === 'string' && r.title ? { title: r.title } : {})
        }))
    : []
  return { ...(query ? { query } : {}), results }
}

/** A finished `open_url`: the page it read — from its result (a text part holding `{url, content}`), or else
 *  from the address it was asked for. */
function fetchOf(args: string, result: unknown): WebFetch | null {
  const part = Array.isArray(result) ? result.find((p) => isObj(p) && p.type === 'text') : undefined
  const read = parseJson(isObj(part) ? part.text : result)
  const asked = parseJson(args)
  const url =
    (isObj(read) && typeof read.url === 'string' && read.url) ||
    (isObj(asked) && typeof asked.url === 'string' && asked.url) ||
    ''
  return url ? { url } : null
}

/** One message part: text, thinking (counted only), or a reference to a page the search found. */
function readPart(part: unknown, state: SearchState, events: StreamEvent[]): void {
  if (typeof part === 'string') {
    if (part) {
      state.text += part
      events.push({ type: 'delta', text: part })
    }
    return
  }
  if (!isObj(part)) return
  if (part.type === 'text' && typeof part.text === 'string' && part.text) {
    state.text += part.text
    events.push({ type: 'delta', text: part.text })
  } else if (part.type === 'thinking' && Array.isArray(part.thinking)) {
    const chars = part.thinking.reduce(
      (n: number, t: unknown) => n + (isObj(t) && typeof t.text === 'string' ? t.text.length : 0),
      0
    )
    if (chars) events.push({ type: 'reasoning', chars })
  } else if (part.type === 'tool_reference' && typeof part.url === 'string' && part.url) {
    state.referenced.push({
      url: part.url,
      ...(typeof part.title === 'string' && part.title ? { title: part.title } : {})
    })
  }
}

export function interpretSearch(raw: unknown, state: SearchState): StreamEvent[] {
  const ev = raw as Record<string, any>
  const events: StreamEvent[] = []
  switch (ev?.type) {
    case 'conversation.response.started':
      events.push({ type: 'provider', name: 'Mistral' })
      break
    case 'message.output.delta':
      readPart(ev.content, state, events)
      break
    case 'tool.execution.started':
      state.runs.set(String(ev.id), {
        kind: String(ev.function ?? ev.name ?? ''),
        args: String(ev.arguments ?? '')
      })
      break
    case 'tool.execution.delta': {
      const run = state.runs.get(String(ev.id))
      if (run && typeof ev.arguments === 'string') run.args += ev.arguments
      break
    }
    case 'tool.execution.done': {
      const run = state.runs.get(String(ev.id)) ?? { kind: String(ev.function ?? ''), args: '' }
      const result = isObj(ev.info) ? ev.info.result : undefined
      if (run.kind === 'open_url') {
        const page = fetchOf(run.args, result)
        if (page) state.fetches.push(page)
      } else state.searches.push(searchOf(run.args, result))
      break
    }
    case 'conversation.response.done': {
      state.done = true
      const u = ev.usage ?? {}
      const billed = Number(u.connectors?.web_search)
      const lookups: Record<string, number> = {}
      if (state.searches.length) lookups.web_search_requests = state.searches.length
      if (state.fetches.length) lookups.web_fetch_requests = state.fetches.length
      events.push({ type: 'finish', reason: 'stop' })
      events.push(
        mistralUsage(state.model, {
          prompt: u.prompt_tokens,
          completion: u.completion_tokens,
          readTokens: Number(u.connector_tokens) || 0,
          searches: Number.isFinite(billed) ? billed : state.searches.length + state.fetches.length,
          lookups,
          endpoint: 'global'
        })
      )
      break
    }
    case 'conversation.response.error':
      throw streamError(ev, 'Mistral reported the conversation as failed.')
  }
  return events
}

/**
 * End of a completed reply: the searches with their pages, the pages read, and every page as a citation —
 * cited when the reply's text names its address or references it, otherwise marked uncited, so a research
 * leg can match a written source against all of them.
 */
export function searchEvents(state: SearchState): StreamEvent[] {
  const pages = new Map<string, Citation>()
  for (const r of state.referenced) pages.set(r.url, { ...r })
  const offer = (url: string, title?: string): void => {
    if (pages.has(url)) return
    pages.set(url, {
      url,
      ...(title ? { title } : {}),
      ...(state.text.includes(url) ? {} : { uncited: true })
    })
  }
  for (const s of state.searches) for (const r of s.results ?? []) offer(r.url, r.title)
  for (const f of state.fetches) offer(f.url, f.title)
  const citations = [...pages.values()]
  return [
    ...(state.searches.length ? [{ type: 'web_searches' as const, searches: state.searches }] : []),
    ...(state.fetches.length ? [{ type: 'web_fetches' as const, fetches: state.fetches }] : []),
    ...(citations.length ? [{ type: 'citations' as const, citations }] : [])
  ]
}
