/**
 * What a request of the mode's own calls may cost, said on the button before it is pressed: a model's price
 * per million tokens and an estimate's tokens turned into dollars. The list price of a direct provider is
 * known on this computer; an OpenRouter model's price is asked of OpenRouter, only with a key (its answers are
 * kept for an hour, ai/providers/openrouterListings.ts) — every place that asks is named in the privacy notice.
 */
import { fetchPricing, getApiKey } from '../ai/client'
import { priceOn } from '../ai/directModels'
import { getModels } from '../ai/models'
import { PROVIDER_CAPS } from '../../shared/providerCaps'

/** Dollars per million tokens. */
export type Price = { input: number; output: number }

/** Tokens a call may take, low to high. */
export interface TokenRange {
  input: { low: number; high: number }
  output: { low: number; high: number }
}

/** A model's price as it is billed, or null when it is not known here. */
export async function priceOf(id: string): Promise<Price | null> {
  const m = getModels().find((x) => x.id === id)
  if (m && PROVIDER_CAPS[m.provider ?? 'openrouter'].pricing === 'list') return priceOn(m) ?? null
  if (!getApiKey('openrouter')) return null
  try {
    return (await fetchPricing([id]))[id] ?? null
  } catch {
    return null
  }
}

/** What `tokens` cost at `price`, low to high. */
export const costOf = (tokens: TokenRange, price: Price): { low: number; high: number } => ({
  low: (tokens.input.low * price.input + tokens.output.low * price.output) / 1_000_000,
  high: (tokens.input.high * price.input + tokens.output.high * price.output) / 1_000_000
})

/** The label a model goes by in the app's lists, else its id. */
export const modelLabel = (id: string): string => getModels().find((m) => m.id === id)?.label ?? id
