/** What the assortment's charts draw, worked out from the tree the backend sends: chains of nodes folded into one,
 *  negative contributions left out, a colour per branch, and the largest products with their running share. */
import { NEUTRAL_GREY, STACK_PALETTE } from '../../lib/palette'
import { lighten } from '../results/chartUtils'
import type { ChartBranch, ChartItem } from './assortmentApi'

/** One shape of the chart: ECharts reads `value` and `itemStyle`, the rest is ours. */
export interface TreeShape {
  id: string
  name: string
  value: number
  kind: ChartItem['kind']
  /** The node to open when this is clicked: itself, or for a product the node it is in. */
  opens: string | null
  itemStyle: { color: string }
  label: { color: string; show?: boolean; rotate?: 'tangential'; width?: number }
  /** Stands in for a level the tree does not have here: no name of its own. */
  filler?: boolean
  children?: TreeShape[]
}

export const isBranch = (i: ChartItem): i is ChartBranch => i.kind !== 'product'

/** A node that holds nothing but one other node says the same thing twice: its name stays, and what is below the
 *  inner one moves up. */
function folded(b: ChartBranch): ChartBranch {
  let inner = b
  while (inner.children.length === 1 && isBranch(inner.children[0])) inner = inner.children[0]
  return { ...b, children: inner.children }
}

/** Ink that reads on a fill, by its relative luminance. */
export function inkOn(color: string): string {
  const [r, g, b] = color.startsWith('#')
    ? [1, 3, 5].map((i) => parseInt(color.slice(i, i + 2), 16))
    : (color.match(/\d+/g) ?? ['255', '255', '255']).map(Number)
  const lin = (c: number): number => {
    const s = c / 255
    return s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4
  }
  return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b) > 0.25 ? '#17240a' : '#ffffff'
}

/** How far the levels below a branch fade from its colour. */
const FADE = [0, 0.3, 0.5, 0.62]

function shape(i: ChartItem, base: string, depth: number, parent: string | null): TreeShape | null {
  const color = depth ? lighten(base, FADE[Math.min(depth, FADE.length - 1)]) : base
  const own = { id: i.id, name: i.name, kind: i.kind, itemStyle: { color }, label: { color: inkOn(color) } }
  if (!isBranch(i)) return i.footprint > 0 ? { ...own, value: i.footprint, opens: parent } : null
  const children = folded(i).children.flatMap((c) => shape(c, base, depth + 1, i.id) ?? [])
  // Its size is what is drawn of it: with a credit left out, more than its net footprint.
  return children.length
    ? { ...own, value: children.reduce((n, c) => n + c.value, 0), opens: i.id, children }
    : null
}

/** The shapes of the chart, a colour for each of the first level. `colors` remembers which one a branch got, the
 *  largest first, so it keeps it when the units sold or the indicator change the order; past the palette it is grey. */
export function shapes(items: ChartItem[], colors: Map<string, string>): TreeShape[] {
  for (const i of items) if (!colors.has(i.id)) colors.set(i.id, STACK_PALETTE[colors.size] ?? NEUTRAL_GREY)
  return items.flatMap((i) => shape(i, colors.get(i.id)!, 0, null) ?? [])
}

/** Whether a text, broken between words, fits a box: no word wider than it, and no more lines than it holds. */
export function fits(text: string, width: number, height: number, char: number, line: number): boolean {
  let lines = 0
  for (const part of text.split('\n')) {
    let used = Infinity
    for (const word of part.split(/\s+/)) {
      const w = word.length * char
      if (w > width) return false
      if (used + char + w > width) {
        lines += 1
        used = w
      } else used += char + w
    }
  }
  return lines * line <= height
}

/** How many levels lie below, this one included. */
export const depthOf = (all: TreeShape[]): number =>
  all.length ? 1 + Math.max(...all.map((s) => depthOf(s.children ?? []))) : 0

/** The same shapes with every product in the outermost ring: where the tree is less deep, its branch reaches out
 *  to it, so the rings do not end raggedly. */
export function ringed(all: TreeShape[], depth = depthOf(all)): TreeShape[] {
  return all.map((s) => {
    if (s.children) return { ...s, children: ringed(s.children, depth - 1) }
    let out = s
    for (let d = depth; d > 1; d--)
      out = { ...s, filler: true, label: { ...s.label, show: false }, children: [out] }
    return out
  })
}

export interface Leaf {
  id: string
  name: string
  footprint: number
  model: string | null
  chat_id: string | null
}

/** Every product below, the largest first. */
export function leaves(items: ChartItem[]): Leaf[] {
  const out: Leaf[] = []
  const walk = (i: ChartItem): void => (isBranch(i) ? i.children.forEach(walk) : void out.push(i))
  items.forEach(walk)
  return out.sort((a, b) => b.footprint - a.footprint)
}

/** How many of the products, the largest first, make up `part` of the sum; null where credits or nothing at all
 *  leave no such count. */
export function makeUp(all: Leaf[], part: number): number | null {
  const total = all.reduce((n, l) => n + l.footprint, 0)
  if (!all.length || all.some((l) => l.footprint < 0) || total <= 0) return null
  let sum = 0
  return all.findIndex((l) => (sum += l.footprint) >= total * part * (1 - 1e-9)) + 1
}
