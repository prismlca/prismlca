/**
 * The portfolio's knowledge base as the page reads and changes it (backend orchestration/knowledge_routes.py):
 * the entries, one entry's history and the models that used it, and a person's own writes. What the base
 * refuses comes back as an answer (`refused`, with the entries it names), not as an error.
 */
import type { EntryObjection } from '../../../../shared/orchestration'
import { api } from '../../lib/api'

export interface KnowledgeEntry {
  id: string
  version: number
  state: 'active' | 'withdrawn'
  topic: string
  statement: string
  scope: Record<string, string>
  key?: string | null
  value?: number | null
  unit?: string | null
  low?: number | null
  high?: number | null
  estimated?: boolean
  basis?: string
  author: { kind?: string; role?: string; label?: string }
  family: string | null
  seen: boolean
  uses?: number
  created_at: string
  updated_at: string
  /** The datasets its statement and basis cite by code, by name (backend cited_datasets.py). */
  datasets?: CitedDatasets
  /** A worker's entry: in how many of the portfolio's families it holds, and for how many that is still open. */
  reach?: { concerned: number; open: number; of: number }
  /** What the reviewer of the pilot that wrote it said against it. */
  objection?: EntryObjection
}

/** A model that used an entry, and where it stands now. */
export interface UsingModel {
  binding_id: string
  database: string
  state: string
  version: number
  inherited: number
  product_name: string | null
  chat_id: string | null
}

export interface KnowledgeDetail extends KnowledgeEntry {
  history: Array<{
    version: number
    reason: string | null
    created_at: string
    statement?: string
    value?: number
  }>
  models: UsingModel[]
  families: EntryFamilies
}

/** Where an entry stands with a family: written in or for it, concerning it or not, a model that could not tell, or
 *  nobody asked yet. Only `no` keeps it from the family's workers and models. */
export interface FamilyStanding {
  family: string
  stands: 'home' | 'yes' | 'no' | 'unsure' | 'open'
  by: 'ai' | 'person' | null
  reason: string | null
}

export interface EntryFamilies {
  list: FamilyStanding[]
  /** A person wrote it for one family: there is nothing to sort. */
  fixed: boolean
  /** A worker's: whom it concerns is sorted, not named. */
  by_worker: boolean
}

/** An entry that finished models are not checked against: sorted out for their families. */
export interface KeptBack {
  id: string
  version: number
  topic: string
  families: string[]
  models: number
}

/** One side of a contradiction: a knowledge entry as it reads now, or a profile setting or fixed rule. */
export interface ConflictSide {
  name: string
  label: string
  version?: number
  topic?: string
  statement?: string
  datasets?: CitedDatasets
  value?: unknown
}

/** Two things that models could not follow together (backend knowledge_conflicts.py). */
export interface KnowledgeConflict {
  entry: ConflictSide
  other: ConflictSide
  /** The models that named it, each for the entry it could not follow; the first ones, `model_count` counts all. */
  models: Array<{
    binding_id: string
    database: string
    product_name: string | null
    chat_id: string | null
    entry: string
    reason: string | null
  }>
  model_count: number
  /** What a person said when it was settled before, if models named it again since. */
  note: string | null
}

export interface Refused {
  refused: string
  code: string
  entries: KnowledgeEntry[]
}

export interface Changed {
  entry: KnowledgeEntry
  affected: UsingModel[]
}

export const isRefused = (x: object): x is Refused => 'refused' in x

const B = '/api/v1/orchestration'
const enc = encodeURIComponent

export const knowledgeApi = {
  /** A page of entries, how many the search keeps (`total`), and how many from followers wait (`unseen`). */
  list: (portfolioId: string, query = '', group: 'unseen' | null = null, offset = 0) => {
    const q = new URLSearchParams()
    if (query.trim()) q.set('query', query.trim())
    if (group) q.set('group', group)
    if (offset) q.set('offset', String(offset))
    const qs = q.toString()
    return api<{ entries: KnowledgeEntry[]; total: number; unseen: number; offset: number; limit: number }>(
      'GET',
      `${B}/portfolios/${enc(portfolioId)}/knowledge${qs ? `?${qs}` : ''}`
    )
  },
  detail: (id: string) => api<KnowledgeDetail>('GET', `${B}/knowledge/${enc(id)}`),
  write: (portfolioId: string, entry: Record<string, unknown>, distinctFrom: string[] = []) =>
    api<{ entry: KnowledgeEntry } | Refused>('POST', `${B}/portfolios/${enc(portfolioId)}/knowledge`, {
      entry,
      distinct_from: distinctFrom
    }),
  replace: (id: string, version: number, entry: Record<string, unknown>, reason: string) =>
    api<Changed | Refused>('POST', `${B}/knowledge/${enc(id)}/replace`, { version, entry, reason }),
  withdraw: (id: string, version: number, reason: string) =>
    api<Changed | Refused>('POST', `${B}/knowledge/${enc(id)}/withdraw`, { version, reason }),
  /** Say whether an entry concerns these families: above what the model sorted. */
  decideFamilies: (id: string, version: number, families: string[], concerns: boolean) =>
    api<EntryFamilies>('POST', `${B}/knowledge/${enc(id)}/families`, { version, families, concerns }),
  /** How many entries no family, or not every family, is decided for. */
  unsorted: async (portfolioId: string) =>
    Object.keys(
      (
        await api<{ texts: Record<string, unknown> }>(
          'GET',
          `${B}/portfolios/${enc(portfolioId)}/knowledge-sorting`
        )
      ).texts
    ).length,
  keptBack: async (portfolioId: string) =>
    (
      await api<{ entries: KeptBack[] }>(
        'GET',
        `${B}/portfolios/${enc(portfolioId)}/knowledge-sorting/kept-back`
      )
    ).entries,
  conflicts: (portfolioId: string) =>
    api<{ conflicts: KnowledgeConflict[] }>('GET', `${B}/portfolios/${enc(portfolioId)}/knowledge-conflicts`),
  settle: (portfolioId: string, entry: string, other: string, note: string) =>
    api<{ models: number }>('POST', `${B}/portfolios/${enc(portfolioId)}/knowledge-conflicts/settle`, {
      entry,
      other,
      note
    }),
  seen: (portfolioId: string, ids: string[] | null) =>
    api<{ seen: number }>('POST', `${B}/portfolios/${enc(portfolioId)}/knowledge/seen`, { ids })
}

/** An entry's scope in a few words: its family, or every family, then the other parts it names. With `reach`, a
 *  worker's entry: how many families it concerns, for its own is only where it was written. */
export function scopeText(scope: Record<string, string>, reach?: KnowledgeEntry['reach']): string {
  // An entry without a family reaches the followers of every family, also when it names a process or a
  // material: that is said first, so a pilot release does not read like it concerns one family.
  const parts = Object.entries(scope)
    .filter(([k, v]) => v && k !== 'family')
    .map(([k, v]) => `${k} ${v}`)
  if (!reach) return [scope.family || 'every family', ...parts].join(' · ')
  const said = reach.concerned + reach.open >= reach.of && !reach.open
  const families = said
    ? 'every family'
    : `${reach.concerned} of ${reach.of} families${reach.open ? `, ${reach.open} open` : ''}`
  return [...(scope.family ? [scope.family] : []), families, ...parts].join(' · ')
}

/** The number an entry gives, with its range and unit, or nothing. */
export function valueText(e: Pick<KnowledgeEntry, 'value' | 'unit' | 'low' | 'high'>): string {
  if (e.value == null) return ''
  const range = e.low != null && e.high != null ? ` (${e.low}–${e.high})` : ''
  return `${e.value}${range}${e.unit ? ` ${e.unit}` : ''}`
}

/** Datasets an entry's text cites by code: the name and location of each code that names one. */
export type CitedDatasets = Record<string, { name: string; location?: string | null }>

/** A code alone in brackets; or one in a list (after a comma), perhaps called "code"; or one standing free. */
const CODE = /(\s*)\(\s*([0-9a-f]{32})\s*\)|(,\s*|\s*)(?:\bcode\s+)?\b([0-9a-f]{32})\b/g
/** How far before a code, past the dataset's name, the text is searched for it. */
const NEAR = 40
/** What may stand between a dataset's name, its location and the code: quotes, brackets, commas, space. */
const BETWEEN = /^[\s'"‘’“”()[\],:;-]*$/

/** `hay` without the first occurrence of `word` as a word of its own, or null when it has none. */
function withoutWord(hay: string, word: string): string | null {
  const edge = (c: string | undefined): boolean => !c || !/[\p{L}\p{N}]/u.test(c)
  for (let i = hay.indexOf(word); i >= 0; i = hay.indexOf(word, i + 1))
    if (edge(hay[i - 1]) && edge(hay[i + word.length])) return hay.slice(0, i) + hay.slice(i + word.length)
  return null
}

/** Whether the text right before `at` already names the dataset: its name, then its location if it has one, with
 *  nothing else between them and the code — so a code after other words, or one of two regional variants cited
 *  after one name, is never taken for said. */
function named(text: string, at: number, d: CitedDatasets[string]): boolean {
  const before = text.slice(Math.max(0, at - d.name.length - NEAR), at).toLowerCase()
  const i = before.lastIndexOf(d.name.toLowerCase())
  if (i < 0) return false
  const after = before.slice(i + d.name.length)
  const rest = d.location ? withoutWord(after, d.location.toLowerCase()) : after
  return rest !== null && BETWEEN.test(rest)
}

/**
 * An entry's text with the dataset codes it cites put by name. Where the name and location already stand right
 * before the code ("market for glycerine RER (277e…)", "'market for glycerine' (RER, code 277e…)"), the code goes
 * with its brackets or its comma, since the text says it. Otherwise the name takes the code's place: as an item where the
 * code was one in a list, in brackets where it stood alone or free after the text's own words for it ("PP
 * granulate market RER b0ab…" — the dataset's exact name is then beside them). A code no dataset answers to stays.
 */
export function readableText(text: string, datasets: CitedDatasets | undefined): string {
  if (!datasets || !text) return text
  return text.replace(
    CODE,
    (
      match: string,
      lead: string | undefined,
      bracketed: string | undefined,
      sep: string | undefined, // the comma before a code in a list, or the space before a free one
      bare: string | undefined,
      at: number
    ) => {
      const d = datasets[bracketed ?? bare ?? '']
      if (!d) return match
      const name = d.location ? `${d.name}, ${d.location}` : d.name
      if (named(text, at, d)) return ''
      if (bracketed) return `${lead ?? ''}(${name})`
      return sep?.startsWith(',') ? `${sep}${name}` : `${sep ?? ''}(${name})`
    }
  )
}
