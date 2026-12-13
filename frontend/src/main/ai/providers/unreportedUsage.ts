/**
 * What a request cost when its stream ended without the provider's usage report: the user stopped it, a
 * spend ceiling or a failed sibling ended it, or it broke off mid-reply. The provider bills such a request
 * all the same — its prompt, and what it generated until then — and the engine books it once (engine.ts).
 * This module says with which figure.
 *
 * Booked without one, the request counted as a call that cost nothing: the chat's cost limit and the monthly
 * ledger left it out, and a batch run released the money an attempt had held back with that spend unpaid, so
 * a later product was given it again. A transport that knows more says so itself (Anthropic states the prompt
 * when the reply begins: `ChatTransport.unreported`). For the others the figure is estimated here, in this
 * order, and marked `estimated`:
 *
 * 1. at what the same model's reported requests have cost per prompt token in this session, times this
 *    request's prompt. The rate carries what no list price does: the host OpenRouter routed to, how much of a
 *    prompt its cache served, and how much output a request of this model runs to;
 * 2. before the model has reported a cost, at its hand-kept list price (directModels.ts): the prompt as
 *    uncached input — the first request of a conversation finds nothing in the cache — and, where the vendor
 *    bills writing it into the cache, as written (`unreportedWriteFactor`), plus what streamed, times what the
 *    endpoint adds (`ChatTransport.listPriceFactor`: Mistral's EU endpoint);
 * 3. otherwise not at all. An OpenRouter model has no list price here (its prices are fetched only for the
 *    Models table), so its first request of the session, if that is the unreported one, is counted as a call
 *    without a cost.
 *
 * A request that failed before a word of its reply arrived is not estimated (engine.ts): the provider may never
 * have run it, and its retries would each book the prompt again.
 *
 * An estimate either way: a cut-off reply is shorter than a whole one, while a provider that goes on
 * generating after the connection closed bills the rest. Token counts stay out of the report, so that the
 * ledger's columns and the context meter hold only figures a provider measured.
 */
import { estimateChars } from '../contextBudget'
import { priceFor, unreportedWriteFactor } from '../directModels'
import { getModels } from '../models'
import type { ProviderId, StreamChatOpts, StreamEvent } from './types'

export type UsageReport = Extract<StreamEvent, { type: 'usage' }>['usage']

/** Characters to a token, as the context projection counts them before a provider has (contextBudget.ts). */
const CHARS_PER_TOKEN = 4

/** Per provider and model: what its reported requests cost in this session, and the prompt tokens they had. */
const reported = new Map<string, { usd: number; tokens: number }>()

const keyOf = (provider: ProviderId, model: string): string => `${provider}\n${model}`

/** A usage report the provider sent for a request of `model`: its cost goes into the model's rate. Only a
 *  report with both a cost and a prompt count does; the engine never passes its own estimates here. */
export function learnFrom(provider: ProviderId, model: string, usage: UsageReport): void {
  const { cost, prompt_tokens: tokens } = usage
  if (typeof cost !== 'number' || !Number.isFinite(cost) || cost < 0) return
  if (typeof tokens !== 'number' || !Number.isFinite(tokens) || tokens <= 0) return
  const key = keyOf(provider, model)
  const seen = reported.get(key) ?? { usd: 0, tokens: 0 }
  reported.set(key, { usd: seen.usd + cost, tokens: seen.tokens + tokens })
}

/** The size of a request's prompt in tokens: its messages and tool definitions at four characters a token. */
function promptTokens(opts: Pick<StreamChatOpts, 'messages' | 'tools'>): number {
  const tools = opts.tools?.length ? JSON.stringify(opts.tools).length : 0
  return Math.round((estimateChars(opts.messages) + tools) / CHARS_PER_TOKEN)
}

/**
 * The usage to book for a request of `provider` that ended without its report (see the file header).
 * `outputChars` is what had streamed of the reply; `factor` what the endpoint adds to the list price. Empty
 * when nothing gives a figure: the request is then booked as a call without a cost, as before.
 */
export function estimateUnreported(
  provider: ProviderId,
  opts: Pick<StreamChatOpts, 'model' | 'messages' | 'tools'>,
  outputChars: number,
  factor = 1
): UsageReport {
  const prompt = promptTokens(opts)
  const seen = reported.get(keyOf(provider, opts.model))
  if (seen) return { cost: (seen.usd / seen.tokens) * prompt, estimated: true }
  const entry = getModels().find((m) => m.id === opts.model && (m.provider ?? 'openrouter') === provider)
  const price = entry ? priceFor(entry, prompt) : undefined
  if (!entry || !price) return {}
  const output = Math.round(Math.max(0, outputChars) / CHARS_PER_TOKEN)
  const input = prompt * price.input * unreportedWriteFactor(entry, prompt)
  return { cost: (factor * (input + output * price.output)) / 1e6, estimated: true }
}

/** Test seam: forget every rate learned so far. */
export function resetLearnedRates(): void {
  reported.clear()
}
