/**
 * Whether an attempt ended on the provider's trouble rather than its own: an overload, a rate limit, a
 * connection that dropped, a key or balance that every request of the run would hit. Such an attempt is
 * not one of the worker's tries, and the run pauses — every other worker would run into the same.
 *
 * A refusal of the request itself (a context too long, a model that rejects a parameter) is the attempt's
 * own and counts.
 */
import type { AgentResult } from '../ai/agent'
import type { ProviderErrorCode } from '../ai/providers/types'

const PROVIDER_CODES: ReadonlySet<ProviderErrorCode> = new Set([
  'rate_limit',
  'network',
  'stalled',
  'auth',
  'credits',
  'no_key',
  'no_endpoint'
])

/** HTTP statuses of an overloaded or failing service, which the transports report as plain 'http'. */
const OVERLOAD_STATUS = new Set([408, 429, 500, 502, 503, 504, 529])

export function providerFault(result: AgentResult | undefined): boolean {
  if (!result || result.outcome !== 'error' || !result.errorCode) return false
  if (PROVIDER_CODES.has(result.errorCode)) return true
  return result.errorCode === 'http' && OVERLOAD_STATUS.has(result.errorStatus ?? 0)
}
