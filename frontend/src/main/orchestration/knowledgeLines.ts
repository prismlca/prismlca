/**
 * How a knowledge entry reads in a worker's briefing: its id and version, its topic, its statement, and what it
 * settles beside that. An entry listed this way counts as read (knowledgeShown.ts), so all of what it decides is in
 * its line; its basis, the why, is not (a search shows it). Used by the family's entries and by the entries a
 * knowledge re-check hands its worker.
 *
 * Text a model reads, so English, and tested on a model before it changed.
 */

/** What an entry settles beside its statement: the quantity it names, whether it is an estimate, and where it
 *  holds when that is narrower than a family or wider than this one. */
export function entryDetails(k: Record<string, unknown>): string {
  const has = (v: unknown): boolean => v !== null && v !== undefined && v !== ''
  const parts: string[] = []
  const range =
    has(k.low) || has(k.high) ? ` (${has(k.low) ? k.low : '…'}–${has(k.high) ? k.high : '…'})` : ''
  if (has(k.key) || range)
    parts.push(
      `${has(k.key) ? `${String(k.key)} = ` : ''}${has(k.value) ? String(k.value) : ''}${has(k.unit) ? ` ${String(k.unit)}` : ''}${range}`.trim()
    )
  if (k.estimated === true) parts.push('an estimate')
  if (k.estimated === false) parts.push('a source states it')
  const scope = (k.scope && typeof k.scope === 'object' ? k.scope : {}) as Record<string, unknown>
  // Written in another family, or for all of them: the reader judges whether it fits its product.
  if (has(k.written_in)) parts.push(`written in the family ${String(k.written_in)}`)
  else if (scope.family === '') parts.push('every family')
  const narrow = ['material', 'process', 'region', 'period'].filter((p) => has(scope[p]))
  if (narrow.length) parts.push(`only for ${narrow.map((p) => `${p} ${String(scope[p])}`).join(', ')}`)
  // How far a correction would reach (knowledge_reach.py); the tool's description says what it counts.
  if (has(k.used_by)) parts.push(`used by ${String(k.used_by)}`)
  return parts.length ? ` [${parts.join('; ')}]` : ''
}

/** One entry as a line: `K-0003 (v2) Topic: statement [details]`. */
export function entryLine(k: Record<string, unknown>, label?: string): string {
  const said = k.statement ?? k.topic ?? JSON.stringify(k)
  return `${String(k.id)} (v${String(k.version ?? 1)}) ${label ?? String(k.topic ?? '')}: ${String(said)}${entryDetails(k)}`
}
