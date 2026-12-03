/**
 * What both of Mistral's surfaces share (mistral.ts: Chat Completions; mistralSearch.ts: the Conversations
 * API that runs its web search): the address, the error vocabulary, the cost synthesis, and our content
 * parts in Mistral's shape.
 */
import { MISTRAL_EU_PRICE_FACTOR, MISTRAL_WEB_SEARCH_USD_PER_CALL, priceFor } from '../directModels'
import { getModels } from '../models'
import { contextOverflow } from './contextOverflow'
import { AiProviderError, type ChatMessage, type StreamEvent } from './types'

/**
 * Every request goes to Mistral's EU endpoint, which Mistral serves from data centres in the EU and EFTA
 * countries; its global endpoint commits to no location. The one exception is the web search of the research
 * legs: the Conversations API that runs it exists only at the global endpoint (the EU one answered 404,
 * 2026-12-03), so a search goes there (mistralSearch.ts) — PRIVACY.md and Settings say so.
 */
export const MISTRAL_EU_URL = 'https://api.eu.mistral.ai/v1'
export const MISTRAL_GLOBAL_URL = 'https://api.mistral.ai/v1'

/** The error body Mistral sends: `message` (a string, or for a validation error a list), `type`, `code` (a
 *  number or a numeric string) and the status it stands for. A bad key answers `{"detail": …}` instead. */
export interface MistralError {
  message?: unknown
  detail?: unknown
  type?: unknown
  code?: unknown
  raw_status_code?: unknown
}

function parseError(body: string): MistralError {
  try {
    const j = JSON.parse(body)
    return j && typeof j === 'object' ? (j as MistralError) : {}
  } catch {
    return {}
  }
}

/** The error's own words, whatever shape its message took. */
function detailOf(err: MistralError): string {
  const m = err.message ?? err.detail
  if (typeof m === 'string') return m
  if (Array.isArray(m))
    return m
      .map((x) => (x && typeof x === 'object' ? String((x as { msg?: unknown }).msg ?? '') : String(x)))
      .filter(Boolean)
      .join('; ')
  return ''
}

export function translateStatus(status: number, body: string): AiProviderError {
  const err = parseError(body)
  const detail = detailOf(err)
  const code = String(err.code ?? '')
  const type = typeof err.type === 'string' ? err.type : ''
  if (status === 401)
    return new AiProviderError(
      'Mistral API key invalid or missing — check console.mistral.ai → API Keys.',
      'auth'
    )
  // 402 `billing_no_api_budget_configured`: a workspace without a payment method or with its budget used up.
  if (status === 402)
    return new AiProviderError(
      'Mistral has no API budget for this key — set up billing under admin.mistral.ai → Billing.',
      'credits'
    )
  // 403 `tier_not_allowed`: the free tier does not include this model.
  if (status === 403 && /tier/i.test(`${type} ${detail}`))
    return new AiProviderError(
      'This model is not included in your Mistral plan — set up billing under admin.mistral.ai, or pick another model under Settings → AI.',
      'credits'
    )
  if (status === 429)
    return new AiProviderError('Mistral rate limit reached — wait a moment and try again.', 'rate_limit')
  if ((status === 400 || status === 422) && contextOverflow(`${code} ${detail}`))
    return new AiProviderError("Request too long for this model's context window.", 'context')
  // 3004: the model takes no built-in tools, so it cannot search. The research picker offers only models that
  // can; this answers a setting written before that.
  if (code === '3004')
    return new AiProviderError(
      `${detail || 'This model cannot search the web at Mistral.'} — pick Mistral Large 4 or GLM 5.3 as the research model under Settings → AI → Models.`,
      'http'
    )
  if (status === 404 || code === '1500' || /invalid_model/i.test(type))
    return new AiProviderError(
      `${detail || 'Model not found on the Mistral API.'} — pick another model under Settings → AI.`,
      'http'
    )
  // Reasoning effort refused (3051) stays an 'http' error that names the effort: the agent drops the level
  // and sends the round again (chatEffort.ts).
  if (!status) return new AiProviderError(`Mistral: ${detail || 'the response failed.'}`, 'http')
  return new AiProviderError(`Mistral error (HTTP ${status})${detail ? ` — ${detail}` : ''}.`, 'http')
}

/** Overload, rate limits and server faults are worth a second attempt; a refused request is not. */
export const RETRYABLE = new Set([408, 409, 429, 500, 502, 503, 504])

/** A failure reported inside the stream, after the 200: classified and given its retry verdict like a
 *  refused request, by the status it names. */
export function streamError(err: MistralError, fallback: string): AiProviderError {
  const raw = Number(err.raw_status_code ?? err.code)
  const status = Number.isInteger(raw) && raw >= 400 && raw < 600 ? raw : 0
  const e = translateStatus(status, JSON.stringify({ ...err, message: detailOf(err) || fallback }))
  e.retryable = RETRYABLE.has(status)
  if (status) e.status = status
  return e
}

/**
 * Price a request's tokens against the catalogue's list prices (directModels.ts, `priceFor`), plus the fee
 * for each billed web lookup (`searches`). `readTokens` is what the search read on the model's behalf
 * (`connector_tokens`), booked as input: they are tokens the model took in, and a figure on the high side is
 * the safe error for a spend ceiling. `lookups` names the lookups by kind for the chat's lookup row.
 */
export function mistralUsage(
  model: string,
  u: {
    prompt?: number
    cached?: number
    completion?: number
    readTokens?: number
    searches?: number
    lookups?: Record<string, number>
    /** Which endpoint served it: the EU one bills tokens at MISTRAL_EU_PRICE_FACTOR × the list price. */
    endpoint: 'eu' | 'global'
  }
): Extract<StreamEvent, { type: 'usage' }> {
  const entry = getModels().find((m) => m.id === model && m.provider === 'mistral')
  const cached = u.cached ?? 0
  const searches = u.searches ?? 0
  const read = u.readTokens ?? 0
  let cost: number | undefined
  const price = entry && typeof u.prompt === 'number' ? priceFor(entry, u.prompt) : undefined
  if (price && typeof u.prompt === 'number' && typeof u.completion === 'number') {
    const factor = u.endpoint === 'eu' ? MISTRAL_EU_PRICE_FACTOR : 1
    cost =
      (factor *
        ((Math.max(0, u.prompt - cached) + read) * price.input +
          cached * price.cachedInput +
          u.completion * price.output)) /
        1e6 +
      searches * MISTRAL_WEB_SEARCH_USD_PER_CALL
  }
  return {
    type: 'usage',
    usage: {
      ...(cost != null ? { cost, estimated: true } : {}),
      prompt_tokens: typeof u.prompt === 'number' ? u.prompt + read : u.prompt,
      // The prompt as sent, apart from what a search read: the context meter's figure.
      ...(read ? { context_tokens: u.prompt } : {}),
      completion_tokens: u.completion,
      prompt_tokens_details: { cached_tokens: cached },
      ...(u.lookups && Object.keys(u.lookups).length
        ? { server_tool_use: u.lookups }
        : searches
          ? { server_tool_use: { web_search_requests: searches } }
          : {})
    }
  }
}

/** The text of a message's content, other parts left out (system prompts, assistant prose). */
export function contentText(content: ChatMessage['content']): string {
  if (typeof content === 'string') return content
  if (!Array.isArray(content)) return ''
  return content
    .map((p) =>
      (p as { type?: string }).type === 'text' ? String((p as { text?: unknown }).text ?? '') : ''
    )
    .filter(Boolean)
    .join('\n')
}

/**
 * One content part of ours → Mistral's. Text and images (the screenshot tool) keep their shape, without
 * markers Mistral does not know (`cache_control`); an attached PDF goes as a `document_url` data URL, which
 * Mistral reads on its side (measured with Large 4 and GLM 5.3). Anything else is dropped — a new part
 * type has to be added here as well as at its source.
 */
export function partToMistral(p: Record<string, unknown>): Record<string, unknown> | null {
  if (p.type === 'text') return { type: 'text', text: String(p.text ?? '') }
  if (p.type === 'image_url') {
    const img = p.image_url as { url?: string } | string | undefined
    const url = typeof img === 'string' ? img : img?.url
    return url ? { type: 'image_url', image_url: { url } } : null
  }
  if (p.type === 'file') {
    const data = (p.file as { file_data?: string } | undefined)?.file_data
    return data ? { type: 'document_url', document_url: data } : null
  }
  return null
}

/** A user message's content in Mistral's shape: a string as it is, parts through `partToMistral`. */
export function userContent(content: ChatMessage['content']): string | Array<Record<string, unknown>> {
  if (!Array.isArray(content)) return content ?? ''
  return content.map(partToMistral).filter((p): p is Record<string, unknown> => !!p)
}
