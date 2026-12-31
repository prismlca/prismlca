/**
 * Delivered values that look wrong, as the page reads them (backend orchestration/doubt_routes.py): a worker reported
 * them, a person judges them, and the product list is corrected at its source. The product data stay as delivered;
 * a quantity confirmed as wrong puts no result per kg, l or piece until a delivery brings another value.
 */
import { api } from '../../lib/api'

const pf = (id: string): string => `/api/v1/orchestration/portfolios/${encodeURIComponent(id)}`

/** `suspected`: nobody has judged it yet. */
export type Verdict = 'suspected' | 'wrong' | 'right'

export interface ProductDoubt {
  id: string
  product_id: string
  field: string
  /** The field in a sentence: "volume", "net mass", or the list's own column. */
  field_words: string
  delivered: string
  /** What the worker takes for right. */
  likely: string
  reason: string
  state: Verdict
  /** A person's, with "wrong". */
  right_value: string
  /** Judged after the model was built, and not as its worker took it. */
  after_build?: boolean
}

/** With the product and its cell in the list delivered last. */
export interface ListedDoubt extends ProductDoubt {
  key: string
  name: string | null
  family: string | null
  column: string
  cell: string
}

export interface Judgement {
  id: string
  verdict: Verdict
  right_value: string
}

export const doubtsApi = {
  list: (portfolioId: string) => api<{ doubts: ListedDoubt[] }>('GET', `${pf(portfolioId)}/doubts`),
  judge: (portfolioId: string, { id, verdict, right_value }: Judgement) =>
    api<{ judged: boolean }>('PUT', `${pf(portfolioId)}/doubts/${encodeURIComponent(id)}`, {
      verdict,
      right_value
    }),
  export: (portfolioId: string, format: 'xlsx' | 'csv') =>
    api<{ filename: string; base64: string; mime: string; rows: number }>(
      'GET',
      `${pf(portfolioId)}/doubts/export?format=${format}`
    )
}
