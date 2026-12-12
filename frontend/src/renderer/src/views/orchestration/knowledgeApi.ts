/**
 * The portfolio's knowledge base as the page reads and changes it (backend orchestration/knowledge_routes.py):
 * the entries, one entry's history and the models that used it, and a person's own writes. What the base
 * refuses comes back as an answer (`refused`, with the entries it names), not as an error.
 */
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
  list: (portfolioId: string, query = '', group: 'followers' | null = null, offset = 0) => {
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
  seen: (portfolioId: string, ids: string[] | null) =>
    api<{ seen: number }>('POST', `${B}/portfolios/${enc(portfolioId)}/knowledge/seen`, { ids })
}

/** An entry's scope in a few words: its family, or every family, then the other parts it names. */
export function scopeText(scope: Record<string, string>): string {
  // An entry without a family reaches the followers of every family, also when it names a process or a
  // material: that is said first, so a pilot release does not read like it concerns one family.
  const parts = Object.entries(scope)
    .filter(([k, v]) => v && k !== 'family')
    .map(([k, v]) => `${k} ${v}`)
  return [scope.family || 'every family', ...parts].join(' · ')
}

/** The number an entry gives, with its range and unit, or nothing. */
export function valueText(e: Pick<KnowledgeEntry, 'value' | 'unit' | 'low' | 'high'>): string {
  if (e.value == null) return ''
  const range = e.low != null && e.high != null ? ` (${e.low}–${e.high})` : ''
  return `${e.value}${range}${e.unit ? ` ${e.unit}` : ''}`
}
