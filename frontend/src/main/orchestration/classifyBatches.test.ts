import { describe, expect, it } from 'vitest'

import { BatchQueue, FAMILY_LIST_CHARS, FamilyMemory, NAME_OVERHEAD, type Batch } from './classifyBatches'
import type { ClassifyItem } from './classifyPrompt'

/** Under test: a batch sees every family of a long list with the related ones first, and two batches with
 *  a category in common are never out together. */
const item = (id: number, category: string | null): ClassifyItem => ({
  product_id: `p${id}`,
  key: `K${id}`,
  name: `Product ${id}`,
  brand: null,
  category,
  size: null,
  description: null,
  ingredients: null,
  materials: null,
  packaging: null
})
const list = (...categories: (string | null)[]): ClassifyItem[] => categories.map((c, i) => item(i, c))

describe('the families a batch is shown', () => {
  it('all of a long list, those of its own category first, then its neighbours, then by size', () => {
    const memory = new FamilyMemory([
      ...Array.from({ length: 900 }, (_, i) => ({ name: `Food ${i}`, products: 50, categories: ['Food'] })),
      { name: 'Conditioner', products: 1, categories: ['Care > Hair > Rinse'] },
      { name: 'Shampoo', products: 1, categories: ['Food', 'Care > Hair > Wash'] },
      { name: 'Hair mask', products: 2, categories: ['Care > Hair > Rinse'] }
    ])
    const shown = memory.shownTo(list('care > hair > wash'))
    expect(shown).toHaveLength(903)
    expect(shown.slice(0, 3)).toEqual(['Shampoo', 'Hair mask', 'Conditioner'])
  })

  it('its own shallow category comes before the neighbours of a deep one, and stays in at the limit', () => {
    const memory = new FamilyMemory([
      ...Array.from({ length: 2000 }, (_, i) => ({
        name: `${i}`.padEnd(60, 'x'),
        products: 50,
        categories: ['Care > Hair > Rinse']
      })),
      { name: 'Bread', products: 1, categories: ['Food'] }
    ])
    const shown = memory.shownTo(list('Food', 'Care > Hair > Wash'))
    expect(shown[0]).toBe('Bread')
    expect(shown.length).toBeLessThan(2001)
  })

  it('a family named in the run is remembered with its category, in its first spelling', () => {
    const memory = new FamilyMemory([{ name: 'Tea', products: 9, categories: [] }])
    memory.learn('Shampoo', 'Care')
    memory.learn('shampoo', 'Hair')
    expect(memory.shownTo(list('Hair'))).toEqual(['Shampoo', 'Tea'])
  })

  it('past the length limit, the least related and smallest are left out', () => {
    const name = (i: number): string => `${i}`.padEnd(60, 'x')
    const memory = new FamilyMemory([
      ...Array.from({ length: 2000 }, (_, i) => ({
        name: name(i),
        products: 2000 - i,
        categories: ['Food']
      })),
      { name: 'Shampoo', products: 1, categories: ['Care'] }
    ])
    const shown = memory.shownTo(list('Care'))
    expect(shown[0]).toBe('Shampoo')
    expect(shown[1]).toBe(name(0))
    expect(shown.length).toBeGreaterThan(900)
    expect(shown.length).toBeLessThan(2001)
    expect(shown.reduce((n, f) => n + f.length + NAME_OVERHEAD, 0)).toBeLessThanOrEqual(FAMILY_LIST_CHARS)
  })
})

describe('the order of the batches', () => {
  it('beside a batch goes the least related one, never one of its own category', async () => {
    const queue = new BatchQueue(list('Care > Hair', 'Care > Hair', 'Care > Teeth', 'Food'), 1)
    const first = (await queue.next()) as Batch
    const second = (await queue.next()) as Batch
    expect([first.index, second.index]).toEqual([0, 3])
    queue.done(second)
    const third = (await queue.next()) as Batch
    expect(third.index).toBe(2)
    queue.done(third)

    let taken: Batch | undefined
    const waiting = queue.next().then((b) => (taken = b))
    await Promise.resolve()
    expect(taken).toBeUndefined()
    queue.done(first)
    await waiting
    expect(taken?.index).toBe(1)
    expect(await queue.next()).toBeUndefined()
  })

  it('without categories, the batches side by side come from far apart', async () => {
    const queue = new BatchQueue(list(null, null, null, null, null), 1)
    const a = (await queue.next()) as Batch
    const b = (await queue.next()) as Batch
    expect([a.index, b.index]).toEqual([0, 4])
    queue.done(a)
    expect((await queue.next())?.index).toBe(1)
  })

  it('a worker that waits is told when nothing is left', async () => {
    const queue = new BatchQueue(list('Care', 'Care'), 1)
    const a = (await queue.next()) as Batch
    const [x, y] = [queue.next(), queue.next()]
    queue.done(a)
    const got = await Promise.race([x, y])
    expect(got?.index).toBe(1)
    queue.done(got as Batch)
    expect((await Promise.all([x, y])).filter(Boolean)).toHaveLength(1)
  })
})
