import { describe, expect, it } from 'vitest'

import type { RunPreview } from '../../../../shared/orchestration'
import { pilotText, previewText, workOrderText } from './runPreview'

/** The confirmation before a run names how far over its budget the run can end at most. */
const base = {
  products: 12,
  workers: 4,
  budgetUsd: 50,
  capUsd: 4,
  surchargeUsd: 0.93,
  overrunUsd: 3.72,
  dearestUsd: 0.31,
  requests: 40
}

describe('the run preview', () => {
  it('names the largest possible overrun and where the margin comes from', () => {
    const text = previewText(base)
    expect(text).toContain('Up to 4 products are built at a time')
    expect(text).toContain('The run’s budget is $50.00')
    expect(text).toContain('$0.93 for requests still in flight when its cap trips')
    expect(text).toContain('three requests as dear as the dearest so far, $0.31')
    expect(text).toContain(
      'At worst it ends $3.72 over its budget, as long as no request costs more than $0.31'
    )
  })

  it('says the requests in flight are limited for the run, not for each product', () => {
    // One product's research legs can run side by side beyond three; the run's limit is workers × three.
    expect(previewText(base)).toContain(
      'three requests per product being built run at once, shared by all of them: one product can have more'
    )
    expect(previewText({ ...base, budgetUsd: 0 })).toContain('shared by all of them')
    // With one product at a time the run's limit is that product's own.
    expect(previewText({ ...base, workers: 1 })).not.toContain('shared by all of them')
  })

  it('says the margin is a guess before any request was booked', () => {
    const text = previewText({ ...base, surchargeUsd: 0.4, overrunUsd: 1.6, dearestUsd: 0, requests: 0 })
    expect(text).toContain('a tenth of the cap, until runs of this portfolio have shown what a request costs')
    expect(text).toContain('$1.60 over its budget')
  })

  it('without a budget, says what the products may cost in all', () => {
    const text = previewText({ ...base, budgetUsd: 0, workers: 1, products: 3 })
    expect(text).toContain('One product is built at a time')
    expect(text).toContain(
      'The profile sets no budget for the run: 3 products cost $12.00 if every one spends its whole cap, and each ' +
        'may end up to $0.93 above it'
    )
    // The run's requests in flight are shared: one product may have every worker's share of them.
    expect(previewText({ ...base, budgetUsd: 0, products: 1 })).toContain('each may end up to $3.72 above it')
  })

  it('names the pilots built first and says the rest of a family waits for its release', () => {
    const pilots = [
      { product_id: 'p1', product: 'Shampoo Mild', family: 'Shampoo', reason: '' },
      { product_id: 'p2', product: 'Shampoo Family', family: 'Shampoo', reason: '' }
    ]
    const text = previewText({ ...base, pilots, followers: 10, followerCapUsd: 1.5 })
    expect(text).toContain('It builds 2 pilots first (Shampoo Mild, Shampoo Family) and then waits for you')
    expect(text).toContain(
      'the other 10 products are built family by family, once you have looked at a family’s pilots and released it'
    )
    expect(text).toContain('each with a cap of $1.50')
    // One pilot per family, as a new profile builds, and one product to follow: singular throughout.
    const one = previewText({ ...base, pilots: pilots.slice(0, 1), followers: 1, followerCapUsd: 1.5 })
    expect(one).toContain(
      'It builds one pilot first (Shampoo Mild) and then waits for you: the other product is built once you have ' +
        'looked at its family’s pilot and released the family, with a cap of $1.50.'
    )
    const two = [pilots[0], { product_id: 'p3', product: 'Hand soap Aloe', family: 'Hand soap', reason: '' }]
    expect(previewText({ ...base, pilots: two, followers: 4, followerCapUsd: 1.5 })).toContain(
      'once you have looked at a family’s pilot and released it'
    )
    // Released by the run itself: it says so, and what still holds the spending.
    const auto = { ...base, pilots, followers: 10, followerCapUsd: 1.5, pilotRelease: 'automatic' as const }
    expect(previewText(auto)).toContain(
      'and does not wait for you: the other 10 products follow family by family, as soon as a family’s pilots are ' +
        'built and checked, each with a cap of $1.50. What the AI review finds in a pilot holds nothing back.'
    )
    expect(previewText(auto)).not.toContain('waits for you: ')
    expect(previewText(auto)).toContain('After the start, only the budget holds the spending.')
    expect(previewText({ ...auto, budgetUsd: 0 })).toContain('only you hold the spending')
    expect(previewText({ ...base, pilots, followers: 0 })).not.toContain('pilot')
    expect(previewText({ ...base, pilots: [], followers: 12, followerCapUsd: 1.5 })).toContain(
      'All 12 products belong to families released before'
    )
    expect(previewText({ ...base, pilots: [], followers: 1, followerCapUsd: 1.5 })).toContain(
      'The product belongs to a family released before: it is built from what that settled, with a cap of $1.50.'
    )
  })

  it('says where the run’s models are found, before what leaves the computer', () => {
    const text = previewText(base, 'Anthropic')
    expect(text).toContain(
      'filed in the portfolio’s folder on the Overview, in subfolders that follow its tree.'
    )
    expect(text.indexOf('portfolio’s folder')).toBeLessThan(text.indexOf('What goes to Anthropic'))
  })

  it('says what goes to which provider, at the click that sends it', () => {
    const text = previewText(base, 'Anthropic')
    expect(text).toContain(
      'What goes to Anthropic: for each product, the data delivered for it (never sales figures or private columns)'
    )
    expect(text).toContain('unless “Learn from released models” is off')
    expect(previewText(base)).not.toContain('What goes to')
  })

  it('says when a cap is the default because the profile sets none', () => {
    // A cap of 0 is no "no cap", unlike a budget of 0: the run holds the default, and the dialog names it.
    expect(previewText({ ...base, capSource: 'default' })).toContain(
      'each may spend up to the default cap of $4.00 (the profile sets no cap)'
    )
    expect(previewText({ ...base, capSource: 'profile' })).toContain('each may spend up to its cap of $4.00')
    const pilots = [{ product_id: 'p1', product: 'Shampoo Mild', family: 'Shampoo', reason: '' }]
    const followers = { ...base, pilots, followers: 3, followerCapUsd: 4 }
    expect(previewText({ ...followers, followerCapSource: 'pilot' })).toContain(
      'each with a pilot’s cap of $4.00 (the profile sets none for followers)'
    )
    expect(previewText({ ...followers, followerCapSource: 'default' })).toContain(
      'each with the default cap of $4.00 (the profile sets no cap)'
    )
  })
})

describe('the start of a work order', () => {
  const order = { ...base, products: 3, workers: 3, planned: 5, ending: 2, modelLabel: 'Claude Sonnet' }

  it('says how many targets go to an AI worker, with which model, and that the plan costs nothing', () => {
    const text = workOrderText(order)
    expect(text).toContain('3 targets go to an AI worker (Claude Sonnet), which changes each model')
    expect(text).toContain('5 targets follow the plan step by step, at no cost.')
    expect(text).toContain('2 targets end at once')
    expect(text).toContain('Up to 3 products are changed at a time')
    expect(text).toContain('Each product being changed holds back another $0.93')
    const one = workOrderText({ ...order, products: 1, workers: 1, planned: 0, ending: 0 })
    expect(one).toContain('One target goes to an AI worker (Claude Sonnet), which changes its model')
    expect(one).not.toContain('plan step by step')
    expect(one).toContain('One product is changed at a time')
  })

  it('says what goes to the provider for a target an AI worker changes', () => {
    expect(workOrderText(order, 'OpenRouter')).toContain(
      'What goes to OpenRouter: for each target an AI worker changes, its model, the data delivered for its product (never sales figures or private columns)'
    )
    expect(workOrderText(order)).not.toContain('What goes to')
  })

  it('says what each family’s literature search is told and what it costs, before it is sent', () => {
    const asked = {
      product_kind: 'shampoo',
      sizes: ['250 ml'],
      bases: ['l'],
      indicator: 'climate change',
      unit: 'kg CO2-Eq',
      boundary: 'cradle-to-gate',
      stages: [],
      country: 'DE'
    }
    const research = {
      families: [
        { family: 'Hair › Shampoo', asked, why: null },
        { family: 'Gifts', asked: { ...asked, product_kind: '' }, why: 'its products give no quantity' }
      ],
      estimateUsd: { low: 0.25, high: 0.45 },
      capUsd: 1.5,
      off: null
    }
    const text = previewText({ ...base, research })
    expect(text).toContain('literature range of one family — expected $0.25–$0.45 in all, at most $1.50 each')
    expect(text).toContain('shampoo (250 ml), climate change, cradle-to-gate, DE.')
    expect(text).toContain('Not researched: Gifts (its products give no quantity).')
    expect(previewText({ ...base, research: { ...research, off: 'Web search is switched off.' } })).toContain(
      'none is researched: Web search is switched off.'
    )
    expect(previewText(base)).not.toContain('literature')
  })

  it('says how many of the selected products the run does not take', () => {
    expect(previewText(base)).not.toContain('left out')
    expect(previewText({ ...base, leftOut: 1 })).toContain('One selected product is left out: its model is')
    expect(previewText({ ...base, leftOut: 3 })).toContain('3 selected products are left out: their model is')
  })

  it('says why the pilots are the pilots, each reason once', () => {
    const best = 'The best-selling product of its family with complete data, by units sold.'
    const pilot = (product: string, reason: string) => ({ product, family: product, reason })
    const text = (pilots: ReturnType<typeof pilot>[]): string =>
      pilotText({ pilots, followers: 3, capUsd: 4 } as unknown as RunPreview)
    expect(text([pilot('Kids', best)])).toContain(`Why this one: ${best}`)
    const three = text([pilot('Kids', best), pilot('Soap', best), pilot('Oil', 'It has no family.')])
    expect(three).toContain(`Why these: Kids and Soap: ${best.slice(0, -1)}; Oil: It has no family.`)
  })
})
