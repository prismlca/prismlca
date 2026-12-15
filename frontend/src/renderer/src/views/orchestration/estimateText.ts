/**
 * What a button that sends requests to the AI provider says before it is pressed: the model that answers and
 * about what it costs — "Propose families for 12 · Claude Sonnet · about $0.02–$0.09". The model alone when its
 * price is not known on this computer (no OpenRouter key, a model without a list price).
 */

type Range = { low: number; high: number }

/** Dollars to the cent, and a cent at least: "about" says the rest. */
function usd(n: number): string {
  return `$${Math.max(n, 0.01).toFixed(n < 1 ? 2 : 1)}`
}

/** An estimate in words, never a bound — the requests are not capped at it: "about $0.12" when both ends come to
 *  the same figure, else "about $0.02–$0.09"; null when unknown. */
export function costPhrase(range: Range | null | undefined): string | null {
  if (!range) return null
  const low = usd(range.low)
  const high = usd(range.high)
  return low === high ? `about ${high}` : `about ${low}–${high}`
}

/** The part a button adds to its label: " · <model> · about <cost>", or " · <model>" without a price. */
export function estimateSuffix(modelLabel: string, range: Range | null | undefined): string {
  const cost = costPhrase(range)
  return ` · ${modelLabel}${cost ? ` · ${cost}` : ''}`
}
