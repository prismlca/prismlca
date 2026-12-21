/**
 * The one way a stream's cost reaches a ledger, and the one loop for tool-less requests.
 *
 * Every consumer of `streamChat` used to write its own `for await` block with its own copy of the
 * usage→onCost mapping — eleven of them, byte-for-byte alike apart from the accumulator. Copies of a
 * billing block are exactly how V166 happened (four calls in the dialog, three in ai-usage.json):
 * one site forgets the mapping and the money is spent but never booked. With `costOf` as the only
 * spelling of the mapping and `collectText` as the loop for the plain "send, read the answer, bill"
 * case, forgetting is no longer a thing a call site can do.
 */
import { streamChat } from './client'
import { getActiveProvider } from './providers/state'
import type { ChatMessage, Citation, ProviderReplay, StreamChatOpts, WebSearch } from './providers/types'
import { createRequestLog, sentChars } from './requestLog'

/** The usage payload of a stream's `usage` event — see providers/types.ts. */
type StreamUsage = {
  cost?: number
  request_id?: string
  prompt_tokens?: number
  completion_tokens?: number
  prompt_tokens_details?: { cached_tokens?: number }
}

/** What an onCost callback takes. One booking per request — the transport guarantees exactly one
 *  usage event, this is the one place its fields are picked out. */
export interface CostSample {
  cost?: number
  prompt?: number
  cached?: number
  completion?: number
  /** The request it was billed for, when the transport named it (engine.ts). */
  requestId?: string
}

/** Which part of a turn a request belonged to: the main loop, a research leg, the reviewer, the history
 *  summariser. A ledger that books per turn says with it where the money went. */
export type UsageLeg = 'main' | 'research' | 'review' | 'summary'

export function costOf(usage: StreamUsage): CostSample {
  return {
    cost: usage.cost,
    prompt: usage.prompt_tokens,
    cached: usage.prompt_tokens_details?.cached_tokens,
    completion: usage.completion_tokens,
    ...(usage.request_id ? { requestId: usage.request_id } : {})
  }
}

/**
 * Send one request that wants text back and return the assembled text, billing on the way.
 *
 * Deliberately minimal: no tool execution, no phase ticks — the call sites that run tools (the agent
 * loop, the chapter writer's lookup rounds) keep their own loop and share only `costOf`. `tools` may
 * ride along all the same: a conversation that offered them before has to offer the same list again,
 * or the provider's prefix cache is lost (writer/promptCache.ts). Calls the model makes anyway come
 * back through `onToolCalls` and are never run here. `temperature: null` is what every caller sent.
 */
export async function collectText(opts: {
  model: string
  messages: ChatMessage[]
  /** The tool list the conversation was offered before; see above. */
  tools?: StreamChatOpts['tools']
  cacheTail?: StreamChatOpts['cacheTail']
  sessionId?: StreamChatOpts['sessionId']
  /** Each piece of text as it arrives, for a caller that shows progress. */
  onDelta?: (text: string) => void
  /** Tool calls the model asked for instead of (or beside) text. Reported, never executed. */
  /** The round's calls, and what the provider needs back with them (store both via assistantToolTurn). */
  onToolCalls?: (
    calls: Array<{ id: string; name: string; arguments: string }>,
    replay?: ProviderReplay
  ) => void
  signal?: AbortSignal
  onCost?: (model: string, sample: CostSample) => void
  webSearch?: boolean
  /** Allow list for the provider's web tools; see StreamChatOpts.webDomains. */
  webDomains?: string[]
  /** Hosts the provider's search leaves out; see StreamChatOpts.webSearchExcluded. */
  webSearchExcluded?: string[]
  /** Ceiling on the provider's web lookups inside this request; see StreamChatOpts.webLookupsCap. */
  webLookupsCap?: number
  /** A smaller ceiling on page fetches alone; see StreamChatOpts.webFetchCap. */
  webFetchCap?: number
  /** Pages the provider's web search cited, as they arrive (research legs keep them as evidence). */
  onCitations?: (citations: Citation[]) => void
  /** The provider's web searches with what each asked, where its API names them (Anthropic, OpenAI). */
  onSearches?: (searches: WebSearch[]) => void
  reasoningEffort?: StreamChatOpts['reasoningEffort']
  /** The provider this call is pinned to; absent = whichever is active when it runs. */
  provider?: StreamChatOpts['provider']
  /** Settings → AI → Limits "Max tokens per reply"; absent = the default ceiling. */
  maxTokens?: number
  /** The provider's own end-of-answer signal. A stream cut short by an abort returns its partial
   *  text like a finished one and never sends this — the only way to tell the two apart. */
  onFinish?: (reason: string) => void
  /** The caller's spend ceiling (StreamChatOpts.budget): no attempt starts once it has tripped. */
  budget?: StreamChatOpts['budget']
  /** How long a failed request may keep trying (StreamChatOpts.retry); absent = the engine's default. */
  retry?: StreamChatOpts['retry']
  /** Name the request in the app log: with it, the request leaves one line saying who served it, what
   *  it cost and how much of its prompt came from the cache (requestLog.ts). Absent = no line. */
  logAs?: string
}): Promise<string> {
  let text = ''
  const log = opts.logAs
    ? createRequestLog({
        role: opts.logAs,
        model: opts.model,
        provider: opts.provider ?? getActiveProvider(),
        sentChars: sentChars(opts.messages)
      })
    : undefined
  let failed = true
  try {
    for await (const ev of streamChat({
      model: opts.model,
      provider: opts.provider,
      messages: opts.messages,
      tools: opts.tools,
      cacheTail: opts.cacheTail,
      sessionId: opts.sessionId,
      temperature: null,
      signal: opts.signal,
      webSearch: opts.webSearch,
      webDomains: opts.webDomains,
      webSearchExcluded: opts.webSearchExcluded,
      webLookupsCap: opts.webLookupsCap,
      webFetchCap: opts.webFetchCap,
      reasoningEffort: opts.reasoningEffort,
      maxTokens: opts.maxTokens,
      budget: opts.budget,
      retry: opts.retry
    })) {
      log?.event(ev)
      if (ev.type === 'delta') {
        text += ev.text
        opts.onDelta?.(ev.text)
      } else if (ev.type === 'citations') opts.onCitations?.(ev.citations)
      else if (ev.type === 'web_searches') opts.onSearches?.(ev.searches)
      else if (ev.type === 'usage') opts.onCost?.(opts.model, costOf(ev.usage))
      else if (ev.type === 'finish') opts.onFinish?.(ev.reason)
      else if (ev.type === 'tool_calls') opts.onToolCalls?.(ev.calls, ev.replay)
    }
    failed = false
  } finally {
    // A stream ended by its signal returns quietly with what it had: the line says so.
    log?.end({ failed, notes: opts.signal?.aborted ? ['stopped'] : undefined })
  }
  return text
}
