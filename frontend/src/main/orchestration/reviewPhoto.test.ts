import { describe, expect, it } from 'vitest'
import { photoParts } from '../ai/productPhoto'
import { batchPolicy } from './batchPolicy'
import { reviewFrame } from './reviewFrame'
import type { PhotoSeen } from './reviewPhoto'

/** What the delivered data state comes before the photo, for the builder (its caption) and for the reviewer alike. */

const product: PhotoSeen['product'] = {
  id: 'p1',
  key: 'V-1',
  revision: 'r1',
  fields: { name: 'Muesli', description: 'Packed in a paper bag.' },
  provenance: {}
}

describe('the photo in a review', () => {
  it('comes with the delivered data, which the reviewer sees nowhere else', () => {
    const { text } = reviewFrame({ purpose: 'x' }, [], { product })
    expect(text).toContain("the product's photo, which you do not see")
    expect(text).toContain('Packed in a paper bag.')
    // The counter-case stays no finding.
    expect(text).toContain('It is none where the data say nothing about it')
    expect(text).not.toContain('work order for this model')
    expect(reviewFrame({ purpose: 'x' }).text).not.toContain('<product')
  })

  it('names the order that may ask for the photo’s value, on one line', () => {
    const { text } = reviewFrame({ purpose: 'x' }, [], { product, order: 'Take 100 %.\nAs the pack says.' })
    expect(text).toContain('reads: "Take 100 %.\\nAs the pack says."')
  })

  it('reaches the reviews of a work order, which are told the settings the model was built under', () => {
    const deps = {
      api: async () => ({ status: 200, body: {} }),
      taskId: 't-1',
      attemptId: 'a-1',
      rules: { rev: 1, rules: [], skills: [] },
      family: null,
      knowledge: true,
      sharePrecedents: true
    } as Parameters<typeof batchPolicy>[0]
    const built = { profile: { purpose: 'x' }, rules: [] }
    const text = batchPolicy(deps, null, false, built, { product, order: 'Take 100 %.' }).reviewFrame?.text
    expect(text).toContain('Packed in a paper bag.')
    expect(text).toContain('"Take 100 %."')
    // A model whose settings are not on record: the photo is still explained.
    const bare = batchPolicy(deps, null, false, null, { product }).reviewFrame
    expect(bare?.text).toContain('Packed in a paper bag.')
    expect(bare?.tags).toEqual({})
  })
})

describe('the photo’s caption', () => {
  const caption = (ordered?: boolean): string =>
    String(photoParts({ data_b64: '/9j/', current: true, ordered }, { vision: true })[1].text)

  it('puts the delivered data first, then the photo, then what comes from other products', () => {
    expect(caption()).toMatch(/what <product> states, then this photo, then a copied or released model/)
    expect(caption()).toContain('name the contradiction in the concerns')
  })

  it('speaks of a work order only to a worker that has one', () => {
    expect(caption()).not.toContain('<work_order>')
    expect(caption(true)).toContain('<work_order>')
  })
})
