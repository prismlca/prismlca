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

interface ChartNode {
  id: string
  name: string
  footprint: number
}

/** A category or family with everything of the sum below it. */
export interface ChartBranch extends ChartNode {
  kind: 'category' | 'family'
  children: ChartItem[]
}

export interface ChartLeaf extends ChartNode {
  kind: 'product'
  model: string | null
  chat_id: string | null
  state: string
}

export type ChartItem = ChartBranch | ChartLeaf

/** Two shares of the same products: those with a footprint and a revenue. */
export interface AgainstRevenue {
  unit: string
  products: number
  rows: { id: string; name: string; footprint: number; revenue: number }[]
}

export interface AssortmentChart {
  unit: string | null
  children: ChartItem[]
  against_revenue: AgainstRevenue | null
}

/** What is shown: a node (null: the whole portfolio), an indicator (null: the lead one), and whether one piece of
 *  each product stands in the place of the units sold. */
export interface Shown {
  node: string | null
  method: string | null
  each: boolean
}

const asked = (q: Shown): Record<string, string> => ({
  ...(q.node ? { node: q.node } : {}),
  ...(q.method ? { method: q.method } : {}),
  ...(q.each ? { each: 'true' } : {})
})

const at = (portfolioId: string): string =>
  `/api/v1/orchestration/portfolios/${encodeURIComponent(portfolioId)}/assortment`

export const assortmentApi = {
  view: (portfolioId: string, q: Shown & { offset: number; limit: number }) => {
    const params = new URLSearchParams({ offset: String(q.offset), limit: String(q.limit), ...asked(q) })
    return api<AssortmentView>('GET', `${at(portfolioId)}?${params}`)
  },
  chart: (portfolioId: string, q: Shown) => {
    const params = new URLSearchParams(asked(q)).toString()
    return api<AssortmentChart>('GET', `${at(portfolioId)}/chart${params ? `?${params}` : ''}`)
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
