/**
 * The footprint of everything a portfolio sells, as the Assortment tab reads it (backend
 * orchestration/assortment.py). These answers hold sales figures or what they can be worked out from: only the page
 * asks for them, never a prompt or a tool.
 */
import { api } from '../../lib/api'

/** The node of the products without a place in the tree. */
export const UNPLACED = 'none'

/** Footprint per currency unit, or per kg or l sold, over the products that have both. */
export interface Ratio {
  unit: string
  value: number
  products: number
}

export interface Sum {
  /** null when no product counts, never zero for none. */
  footprint: number | null
  /** Its part of the whole portfolio's sum; null where that is not above zero. */
  share: number | null
  products: number
  counted: number
  /** Pieces sold that the list gives a figure for, and those of the products in the sum. */
  pieces: number
  pieces_counted: number
  per_money: Ratio[]
  per_quantity: Ratio[]
  /** The part of the footprint by the state of the models it comes from. */
  states: Record<string, number>
  /** How many products are left out, by reason. */
  reasons: Record<string, number>
}

export interface AssortmentNode extends Sum {
  id: string
  name: string
  is_family: boolean
}

export interface AssortmentRow {
  product_id: string
  key: string
  name: string | null
  family: string | null
  model: string | null
  chat_id: string | null
  state: string
  units: number | null
  sales_unit: string
  per_piece: number | null
  footprint: number | null
  share: number | null
  per_money: Ratio[]
  per_quantity: Ratio[]
  /** Why it has no ratio per kg or l: the delivered quantity is confirmed wrong. */
  quantity_doubt?: string | null
  /** Why the product is not in the sum. */
  why: string | null
}

export interface Delivery {
  file: string
  column: string
  at: string
}

export interface AssortmentView {
  methods: string[][]
  method_keys: string[]
  method: string | null
  unit: string | null
  whole: Sum
  here: Sum
  path: { id: string; name: string }[]
  nodes: AssortmentNode[]
  rows: AssortmentRow[]
  total: number
  /** Products no longer in their list, which are left out. */
  delisted: number
  deliveries: {
    source_id: string
    label: string
    units: Delivery | null
    revenue: Delivery | null
    unread: number
  }[]
}

const at = (portfolioId: string): string =>
  `/api/v1/orchestration/portfolios/${encodeURIComponent(portfolioId)}/assortment`

export const assortmentApi = {
  view: (
    portfolioId: string,
    q: { node: string | null; method: string | null; offset: number; limit: number }
  ) => {
    const params = new URLSearchParams({ offset: String(q.offset), limit: String(q.limit) })
    if (q.node) params.set('node', q.node)
    if (q.method) params.set('method', q.method)
    return api<AssortmentView>('GET', `${at(portfolioId)}?${params}`)
  },
  export: (portfolioId: string, format: 'xlsx' | 'csv', method: string | null) => {
    const params = new URLSearchParams({ format })
    if (method) params.set('method', method)
    return api<{ filename: string; base64: string; mime: string; rows: number }>(
      'GET',
      `${at(portfolioId)}/export?${params}`
    )
  }
}
