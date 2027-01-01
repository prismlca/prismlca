/**
 * What an error of the Anthropic API means: the shared error code a refused request or an error event in the
 * stream stands for, the sentence a person reads, and whether trying again can help.
 */
import { contextOverflow } from './contextOverflow'
import { AiProviderError } from './types'

const isObj = (v: unknown): v is Record<string, unknown> => !!v && typeof v === 'object' && !Array.isArray(v)

function errorOf(body: string): { type: string; message: string } {
  const candidates = [
    body,
    ...body
      .split('\n')
      .filter((l) => l.startsWith('data:'))
      .map((l) => l.slice(5).trim())
  ]
  for (const c of candidates) {
    try {
      const err = JSON.parse(c)?.error
      if (isObj(err)) return { type: String(err.type ?? ''), message: String(err.message ?? '') }
    } catch {
      /* not this shape */
    }
  }
  return { type: '', message: '' }
}

/** Two billing stops arrive as a 400, not as a 402: an empty prepaid balance, and a spending limit the
 *  organization or workspace set for itself. Neither is worth a retry. */
const NO_BALANCE = /credit balance/i
const SPENDING_LIMIT = /reached your specified (?:\w+ )*API usage limits/i
const noCredit = (body: string): boolean => NO_BALANCE.test(body) || SPENDING_LIMIT.test(body)

function errorFor(status: number, type: string, message: string): AiProviderError {
  const detail = message.trim()
  if (status === 401 || type === 'authentication_error')
    return new AiProviderError(
      'Anthropic API key invalid or missing — check platform.claude.com under API keys.',
      'auth'
    )
  if (status === 403 || type === 'permission_error')
    return new AiProviderError(`Anthropic refused the request${detail ? ` — ${detail}` : ''}.`, 'auth')
  if (SPENDING_LIMIT.test(detail)) {
    const until = /regain access on ([^.]+)/i.exec(detail)?.[1]
    return new AiProviderError(
      `The spending limit of your Anthropic account is reached${until ? ` — access returns on ${until}` : ''}. ` +
        'Raise it at platform.claude.com under Limits to go on sooner.',
      'credits'
    )
  }
  if (NO_BALANCE.test(detail) || type === 'billing_error')
    return new AiProviderError(
      'Your Anthropic credit balance is too low — add credits at platform.claude.com under Billing.',
      'credits'
    )
  if (status === 429 || type === 'rate_limit_error')
    return new AiProviderError(
      'Anthropic rate limit reached — wait a moment and try again. The key’s limits are listed at ' +
        'platform.claude.com under Limits.',
      'rate_limit'
    )
  if (status === 413 || type === 'request_too_large')
    return new AiProviderError(
      'Request too large for the Anthropic API — fewer or smaller attachments.',
      'context'
    )
  if (status === 400 && contextOverflow(detail))
    return new AiProviderError("Request too long for this model's context window.", 'context')
  // An organization's admin can turn either web tool off; every request that carries it is then refused.
  const tool = status === 400 ? /\bweb[ _-]?(search|fetch)\b[^.]*\bnot enabled\b/i.exec(detail) : null
  if (tool)
    return new AiProviderError(
      `Web ${tool[1].toLowerCase()} is turned off for your Anthropic organization — an admin can switch ` +
        'it on at platform.claude.com under Settings → Capabilities. Until then, switch web search off ' +
        'for this chat.',
      'http'
    )
  if (status === 404 || type === 'not_found_error')
    return new AiProviderError(
      `${detail || 'Model not found on the Anthropic API.'} — pick another model under Settings → AI.`,
      'http'
    )
  if (status === 529 || type === 'overloaded_error')
    return new AiProviderError(
      'Anthropic is overloaded right now — try again in a moment, or pick another model.',
      'http'
    )
  return new AiProviderError(
    `Anthropic error${status ? ` (HTTP ${status})` : ''}${detail ? ` — ${detail}` : ''}.`,
    'http'
  )
}

export function translateStatus(status: number, body: string): AiProviderError {
  const { type, message } = errorOf(body)
  return errorFor(status, type, message)
}

const RETRYABLE = new Set([408, 429, 500, 502, 503, 504, 529])

export const retryable = (status: number, body: string): boolean => RETRYABLE.has(status) && !noCredit(body)

/** The HTTP status each error type stands for (Anthropic's error docs), for an error that arrives as a
 *  stream event after a 200 — classified and retried like the refused request it would otherwise be. */
const STATUS_OF: Record<string, number> = {
  invalid_request_error: 400,
  authentication_error: 401,
  billing_error: 402,
  permission_error: 403,
  not_found_error: 404,
  request_too_large: 413,
  rate_limit_error: 429,
  api_error: 500,
  timeout_error: 504,
  overloaded_error: 529
}

/** An `error` event inside the stream, as the shared error with its retry verdict. Anthropic documents
 *  the overload as such an event: the request was accepted and then not served. */
export function streamError(type: string, message: string): AiProviderError {
  const status = STATUS_OF[type] ?? 0
  const e = errorFor(status, type, message)
  e.retryable = RETRYABLE.has(status) && !noCredit(message)
  return e
}
