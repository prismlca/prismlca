/**
 * The briefing of a run that takes up an outdated model: the worker learns why it is outdated and that a person
 * may have changed it since, instead of being told an earlier run left it incomplete.
 */
import { describe, expect, it } from 'vitest'
import { parseWorkerBrief } from '../../shared/workerBrief'
import { briefingText, type ModelNow } from './briefing'
import type { Briefing, PreviousAttempt } from './runRecords'
import type { WorkOrderBrief } from './workOrderBriefing'

const built: PreviousAttempt = {
  id: 'a-1',
  n: 1,
  turn_id: 'orc-1',
  state: 'done',
  outcome: 'answered',
  finish_status: 'done',
  finish: { summary: 'Built from the product data.' },
  gate_report: null,
  answers: [],
  inherited: true
}

const briefing = (over: Partial<Briefing> = {}): Briefing => ({
  run: { id: 'run-2', title: 'Rules of December', settings: {} },
  task: { id: 't-2', attempts: 0, chat_id: null },
  product: { id: 'p-1', key: 'A-100', revision: 'rev-1', fields: { name: 'Shampoo 250 ml' }, provenance: {} },
  profile: { rev: 2, body: { methods: [['EF v3.1', 'climate change', 'GWP100']] } },
  rules: { rev: 2, rules: [{ id: 'R1', text: 'Glass is 30 % recycled.' }], skills: [] },
  family: { key: null, path: [] },
  knowledge: [],
  previous_attempt: built,
  ...over
})

const modelNow: ModelNow = {
  processes: [{ code: 'fill', name: 'Filling' }],
  links: 0,
  backgroundLinks: 2,
  reference: [{ code: 'fill', name: 'Filling' }],
  parameters: []
}

const REASON = 'Changed outside a run: Edited exchange “electricity” of “Filling”: amount 0.12 → 0.07 kWh.'

describe('the briefing of an outdated model', () => {
  it('says why it is outdated and that a change made since is kept unless something now says otherwise', () => {
    const text = briefingText(briefing({ outdated: REASON }), {
      model: 'Shampoo',
      capUsd: 3,
      modelNow,
      audit: ['Add exchange electricity 0.12 kWh']
    })
    expect(text).toContain('<outdated>')
    expect(text).toContain(`The first reason recorded: ${REASON}`)
    expect(text).toContain('do not build it again from the start')
    expect(text).toContain(
      'keep the change unless the profile, the fixed rules or the product data now say otherwise'
    )
    expect(text).toContain('This is the last attempt of the earlier run that built this model.')
    expect(text).not.toContain('did not complete it')
    // The model as it is now comes first, then why it is outdated, then what the earlier run did.
    expect(text.indexOf('<model_now>')).toBeLessThan(text.indexOf('<outdated>'))
    expect(text.indexOf('<outdated>')).toBeLessThan(text.indexOf('<previous_attempt'))
    expect(text).not.toContain('<start>')
  })

  it('says nothing of it for a model an earlier run left incomplete', () => {
    const text = briefingText(briefing(), { model: 'Shampoo', capUsd: 3, modelNow, audit: [] })
    expect(text).not.toContain('<outdated>')
    expect(text).toContain('An earlier run worked on this model and did not complete it')
  })

  it('briefs an outdated model without an attempt on record from the model as it is', () => {
    const text = briefingText(briefing({ outdated: REASON, previous_attempt: null }), {
      model: 'Shampoo',
      capUsd: 3,
      modelNow
    })
    expect(text).toContain('<outdated>')
    expect(text).toContain('<model_now>')
    expect(text).not.toContain('<start>')
    expect(text).not.toContain('<previous_attempt')
  })
})

describe('the distribution line of the profile', () => {
  const profile = (body: Record<string, unknown>): Briefing['profile'] => ({
    rev: 3,
    body: { transport_defaults: { distribution_km: 300, mode: 'lorry, unspecified' }, ...body }
  })
  const brief = (body: Record<string, unknown>): string =>
    briefingText(briefing({ profile: profile(body), previous_attempt: null }), {
      model: 'Shampoo',
      capUsd: 3
    })

  it('tells the worker not to model distribution when the boundary ends at the gate', () => {
    for (const boundary of ['cradle-to-gate', 'gate-to-gate']) {
      const text = brief({ boundary })
      expect(text).toContain(`Distribution: outside the system boundary (${boundary}); do not model it.`)
      expect(text).not.toContain('300 km')
    }
  })

  it('keeps the default distance for a boundary that reaches the shop, or none set', () => {
    for (const boundary of ['cradle-to-grave', undefined]) {
      const text = brief({ boundary })
      expect(text).toContain('distribution 300 km by lorry, unspecified')
      expect(text).not.toContain('outside the system boundary')
    }
  })
})

describe('the order of the review in done_when', () => {
  it('asks for all text before the first review, answers in the outcome, and outcomes before the next review', () => {
    const text = briefingText(briefing({ previous_attempt: null }), { model: 'Shampoo', capUsd: 3 })
    const done = text.slice(text.indexOf('<done_when>'), text.indexOf('</done_when>'))
    expect(done).toContain('comments, goal and limitations count as edits')
    expect(done).toContain(
      "Write all of the model's text — comments, assumptions,\ngoal, limitations — before the first one."
    )
    expect(done).toContain('A finding you reject or leave open is\nanswered by its "reason"')
    expect(done).toContain('Record the outcomes before you review again: the next review reads them.')
    // The budget stays the block's last line.
    expect(done.trimEnd().split('\n').at(-1)).toBe('Budget for this product: $3.00.')
  })
})

describe('the briefing as the chat of its worker shows it', () => {
  it('reads as sections under headings, without the tags and without the ids they carry', () => {
    const skills = [{ id: 'sk-1', name: 'Glass bottles', content: 'Use cullet 30 %.' }]
    const text = briefingText(
      briefing({ outdated: REASON, rules: { rev: 2, rules: [], skills } as Briefing['rules'] }),
      { model: 'Shampoo', capUsd: 3, modelNow }
    )
    const brief = parseWorkerBrief(text)!
    expect(brief.intro).toMatch(/^You are building the life-cycle model of ONE product/)
    const titles = brief.sections.map((x) => x.title)
    expect(titles[0]).toBe('Profile')
    expect(titles).toContain('Fixed rules')
    expect(titles).toContain('Model now')
    expect(titles.at(-1)).toBe('Done when')
    // The product's id and revision only identify it: no heading carries them.
    expect(brief.sections.find((x) => x.title === 'Product')?.note).toBe('')
    // A skill inside the fixed rules is a line naming it, its text below it.
    expect(brief.sections.find((x) => x.title === 'Fixed rules')?.body).toContain(
      'Skill: Glass bottles\nUse cullet 30 %.'
    )
    for (const x of brief.sections) expect(x.body).not.toMatch(/^<\/?[a-z_]+/m)
  })

  it('reads a work order the same way', () => {
    const order: WorkOrderBrief = {
      title: 'Green power',
      intent: 'Use French grid electricity.',
      origin: 'user',
      plan: null,
      question: null,
      found: [],
      ops: [],
      product_changes: []
    }
    const text = briefingText(briefing({ work_order: order }), {
      model: 'Shampoo',
      capUsd: 3,
      modelNow
    })
    const brief = parseWorkerBrief(text)!
    expect(brief.intro).toMatch(/^You are changing the existing life-cycle model of ONE product/)
    expect(brief.sections.map((x) => x.title)).toContain('Work order')
  })

  it('leaves a message a person typed as it is, even one quoting the tags', () => {
    expect(parseWorkerBrief('Please check <done_when> in the text')).toBeNull()
    const quoted = 'What does this mean?\n<done_when>\nThe run checks this itself.\n</done_when>'
    expect(parseWorkerBrief(quoted)).toBeNull()
  })

  it('shows an assignment with a section left open as written, so nothing in it is lost', () => {
    const text = briefingText(briefing(), { model: 'Shampoo', capUsd: 3 })
    expect(parseWorkerBrief(text.replace('</product>', ''))).toBeNull()
  })
})

describe('the knowledge entries of the family block', () => {
  it('give each entry all it decides: the quantity with its range, and where it holds when not just this family', () => {
    const text = briefingText(
      briefing({
        family: { key: 'shampoo', path: ['Hair care', 'Shampoo'] },
        knowledge: [
          {
            id: 'K-0001',
            version: 2,
            topic: 'Water share',
            statement: 'Water as balance.',
            key: 'composition.water_fraction',
            value: 0.7,
            unit: 'kg/kg',
            low: 0.6,
            high: 0.8,
            scope: { family: 'shampoo', material: 'O/W emulsion', process: '', region: 'EU', period: '' },
            estimated: true
          },
          {
            id: 'K-0002',
            version: 1,
            topic: 'Electricity',
            statement: 'Country of sale.',
            key: null,
            value: null,
            scope: { family: '', material: '', process: '', region: '', period: '' },
            estimated: false,
            used_by: '3 of 400 products'
          },
          { id: 'K-0003', version: 1, topic: 'Cap', statement: 'PP.', scope: { family: 'shampoo' } }
        ]
      }),
      { model: 'Shampoo', capUsd: 3 }
    )
    expect(text).toContain(
      'K-0001 (v2) Water share: Water as balance. [composition.water_fraction = 0.7 kg/kg (0.6–0.8); an estimate; only for material O/W emulsion, region EU]'
    )
    expect(text).toContain(
      'K-0002 (v1) Electricity: Country of sale. [a source states it; every family; used by 3 of 400 products]'
    )
    expect(text).toContain('K-0003 (v1) Cap: PP.\n')
  })
})

describe('the texts of a copied model', () => {
  const start = (strategy: 'copy' | 'new'): Briefing['start'] =>
    ({
      strategy,
      precedent: { database: 'Shampoo 500 ml', product: 'Shampoo 500 ml', state: 'released' }
    }) as Briefing['start']
  const text = (strategy: 'copy' | 'new'): string =>
    briefingText(briefing({ role: 'follower', previous_attempt: null, start: start(strategy) }), {
      model: 'Shampoo 250 ml',
      capUsd: 2,
      precedentBrief: '# Shampoo 500 ml\nFilling: 0.5 l'
    })

  it('are rewritten where they still speak about the model it was copied from', () => {
    const copy = text('copy')
    expect(copy).toContain('<start kind="copy">')
    expect(copy).toContain('rewrite\nwhat is not true of it')
    expect(copy).toContain('Leave a text that is true of both products')
  })

  it('are no subject for a model built new, which holds no text of another', () => {
    expect(text('new')).not.toContain('rewrite')
  })
})
