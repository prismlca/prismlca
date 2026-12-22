/**
 * What keeps the families of a long list from splitting into synonyms: which batch of a classification run goes out
 * next, and which families it is shown.
 *
 * A model can only reuse a family it sees. So every batch is shown all families, those of its own products'
 * categories first, and two batches that share a category never run side by side, because neither would see what the
 * other is naming.
 */
import type { ClassifyItem } from './classifyPrompt'

/** A family as the backend hands it over: its size, and the categories its products come from. */
export interface KnownFamily {
  name: string
  products: number
  categories: string[]
}

/** The length of the family list in a request, in characters (about 15 000 tokens): room for some 2 500 names. It
 *  bounds the request, not the memory. Past it the least related and smallest families are left out. */
export const FAMILY_LIST_CHARS = 60_000
/** What a name takes in the request beside its own letters: two of indent, quotes, comma, line break. */
export const NAME_OVERHEAD = 6

const levels = (category: string): string[] =>
  category
    .toLowerCase()
    .split(' > ')
    .map((level) => level.trim())

/** How close two category paths are: the levels they share from the root, and the same category closer than any
 *  neighbour, however deep that one lies (a batch can hold "Food" beside "Care > Hair > Wash"). */
function shared(a: string[], b: string[]): number {
  let n = 0
  while (n < a.length && n < b.length && a[n] === b[n]) n += 1
  return n === a.length && n === b.length ? Infinity : n
}

const closeness = (a: string[][], b: string[][]): number =>
  a.reduce((best, x) => b.reduce((m, y) => Math.max(m, shared(x, y)), best), 0)

const categoriesOf = (items: ClassifyItem[]): string[] => [
  ...new Set(items.map((it) => it.category).filter((c): c is string => Boolean(c)))
]

/** The families a list has so far, growing as the run names new ones. */
export class FamilyMemory {
  private readonly byName = new Map<
    string,
    { name: string; products: number; paths: Map<string, string[]> }
  >()

  constructor(families: KnownFamily[]) {
    for (const f of families) {
      const entry = this.entry(f.name)
      entry.products += f.products
      for (const c of f.categories) entry.paths.set(c, levels(c))
    }
  }

  /** The first spelling stays, as it does in the backend. */
  private entry(name: string): { name: string; products: number; paths: Map<string, string[]> } {
    const key = name.toLowerCase()
    let entry = this.byName.get(key)
    if (!entry) this.byName.set(key, (entry = { name, products: 0, paths: new Map() }))
    return entry
  }

  learn(name: string, category: string | null): void {
    const entry = this.entry(name)
    entry.products += 1
    if (category) entry.paths.set(category, levels(category))
  }

  /** The families a batch is shown: nearest category first, larger families first among equals. */
  shownTo(items: ClassifyItem[]): string[] {
    const own = categoriesOf(items).map(levels)
    const ranked = [...this.byName.values()]
      .map((f) => ({ name: f.name, products: f.products, near: closeness(own, [...f.paths.values()]) }))
      .sort((a, b) => b.near - a.near || b.products - a.products)
    const out: string[] = []
    let chars = 0
    for (const { name } of ranked) {
      chars += name.length + NAME_OVERHEAD
      if (chars > FAMILY_LIST_CHARS) break
      out.push(name)
    }
    return out
  }
}

export interface Batch {
  items: ClassifyItem[]
  index: number
  categories: Set<string>
  paths: string[][]
}

/** The batches of a run, handed out so that related products are asked one after the other. */
export class BatchQueue {
  private readonly waiting: Batch[] = []
  private readonly out = new Set<Batch>()
  private wake: (() => void)[] = []

  constructor(items: ClassifyItem[], size: number) {
    for (let start = 0; start < items.length; start += size) {
      const slice = items.slice(start, start + size)
      const categories = categoriesOf(slice)
      this.waiting.push({
        items: slice,
        index: this.waiting.length,
        categories: new Set(categories.map((c) => c.toLowerCase())),
        paths: categories.map(levels)
      })
    }
  }

  get length(): number {
    return this.waiting.length
  }

  /** The next batch, or undefined when none is left. Waits while every batch left shares a category with one that is
   *  out; whoever took a batch says `done`, whatever became of it. */
  async next(): Promise<Batch | undefined> {
    while (this.waiting.length) {
      const batch = this.pick()
      if (batch) {
        this.waiting.splice(this.waiting.indexOf(batch), 1)
        this.out.add(batch)
        return batch
      }
      await new Promise<void>((resolve) => this.wake.push(resolve))
    }
    return undefined
  }

  done(batch: Batch): void {
    this.out.delete(batch)
    const wake = this.wake
    this.wake = []
    for (const resolve of wake) resolve()
  }

  /** The batch least related to those out; among equals the one farthest away in the list, whose order puts similar
   *  products side by side — all there is to go by in a list without categories. */
  private pick(): Batch | undefined {
    const out = [...this.out]
    if (!out.length) return this.waiting[0]
    let best: { batch: Batch; near: number; away: number } | undefined
    for (const batch of this.waiting) {
      if (out.some((o) => [...batch.categories].some((c) => o.categories.has(c)))) continue
      const near = Math.max(...out.map((o) => closeness(batch.paths, o.paths)))
      const away = Math.min(...out.map((o) => Math.abs(o.index - batch.index)))
      if (!best || near < best.near || (near === best.near && away > best.away)) best = { batch, near, away }
    }
    return best?.batch
  }
}
