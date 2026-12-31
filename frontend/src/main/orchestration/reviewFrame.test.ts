import { describe, expect, it } from 'vitest'
import type { ToolCtx } from '../ai/tools/context'
import { TOOL_BY_NAME } from '../ai/tools/index'
import { batchPolicy } from './batchPolicy'
import { frameSettings, reviewFrame } from './reviewFrame'
import type { Profile } from './runRecords'

/**
 * A reviewer inside a batch run is told what the run's profile settled for every product, so a doubt
 * about a setting is not held against the one model under review. The section is the profile itself,
 * each setting under a tag the reviewer cites, so the pilots' release can count the doubts per setting.
 */

const lines = (p: Profile, rules?: Parameters<typeof frameSettings>[1]): string[] =>
  frameSettings(p, rules).map((s) => s.line)

const PROFILE: Profile = {
  purpose: 'Screening footprints of the range, as an overview.',
  background: { database: 'background 3.x' },
  methods: [['IPCC 2021', 'climate change', 'GWP 100a']],
  functional_unit: { primary: '1 piece as sold', secondary: '100 ml' },
  boundary: 'cradle-to-grave',
  stages: ['materials', 'packaging'],
  electricity: 'grid mix of the country of manufacture',
  country_of_sale: 'DE',
  allowed_sources: ['product data', 'background database'],
  web_research: false,
  transport_defaults: { distribution_km: 500, mode: 'lorry' }
}

describe('frameSettings', () => {
  it('names each setting the person made, in the profile’s own words, each under its tag', () => {
    expect(lines(PROFILE, [{ id: 'R1', text: 'Packaging always has its own process.' }, ''])).toEqual([
      '- [S1] Goal of the study, word for word the same in every model of the run: “Screening footprints of the range, as an overview.”',
      '- [S2] Functional unit: 1 piece as sold; also reported 100 ml; “As sold” means the whole article this product’s data describes: every item its content counts, with the packaging; a pack of 20 items is one piece.',
      '- [S3] System boundary: cradle-to-grave',
      '- [S4] Life-cycle stages: materials, packaging',
      '- [S5] Background database: background 3.x',
      '- [S6] Impact methods: IPCC 2021 › climate change › GWP 100a',
      '- [S7] Electricity: grid mix of the country of manufacture',
      '- [S8] Country of sale, recorded as the study’s geography: DE',
      '- [S9] Sources the builder may use, and no other: product data, background database (no web research)',
      "- [S10] Distribution: 500 km by lorry, where the product's data says nothing",
      '- [S11] Fixed rule R1: Packaging always has its own process.'
    ])
  })

  it('explains “as sold” only for one whole article, never against the profile’s own words', () => {
    const own = '1 kg of product as sold, excluding packaging'
    expect(lines({ functional_unit: { primary: own } })[0]).toBe(`- [S1] Functional unit: ${own}`)
    expect(lines({ functional_unit: { primary: '1 diaper' } })[0]).toBe('- [S1] Functional unit: 1 diaper')
  })

  it('numbers only the settings that were made, so a tag means what this profile set', () => {
    const settings = frameSettings({ purpose: 'x', electricity: 'grid mix' }, ['Use the market.'])
    expect(settings.map((s) => [s.tag, s.name])).toEqual([
      ['S1', 'Goal'],
      ['S2', 'Electricity'],
      ['S3', 'Allowed sources'],
      ['S4', 'Fixed rule 1']
    ])
    expect(reviewFrame({ purpose: 'x', electricity: 'grid mix' }, ['Use the market.']).tags).toEqual({
      S1: 'Goal',
      S2: 'Electricity',
      S3: 'Allowed sources',
      S4: 'Fixed rule 1'
    })
  })

  it('says that distribution lies outside a boundary that ends at the gate', () => {
    expect(lines({ boundary: 'cradle-to-gate', transport_defaults: { distribution_km: 500 } })).toContain(
      '- [S3] Distribution: outside the system boundary (cradle-to-gate), so not to be modelled'
    )
  })

  it('names a method family whose indicators are all taken, and web research where it is allowed', () => {
    const made = lines({
      method_family: 'EF v3.1',
      allowed_sources: ['product data', 'web research'],
      web_research: true
    })
    expect(made).toContain('- [S1] Impact methods: every indicator of EF v3.1')
    expect(made).toContain('- [S2] Sources the builder may use, and no other: product data, web research')
  })

  it('hands over a rule in full, as the builder gets it', () => {
    const rule = 'y'.repeat(1900)
    expect(lines({ purpose: 'x' }, [rule]).at(-1)).toBe(`- [S3] Fixed rule 1: ${rule}`)
  })
})

describe('reviewFrame', () => {
  it('keeps a doubt about a setting apart from a model that departs from one', () => {
    const frame = reviewFrame(PROFILE).text
    expect(frame).toMatch(/^SET BY THE RUN, NOT BY THIS MODEL: /)
    // A doubt about a setting keeps an id, so its outcome and the report still carry it, but only one,
    // and never among the grave ones.
    expect(frame).toContain('never under "Blocking" or "Should fix"')
    // One short line: the review log keeps a finding's first line, and the review page shows that.
    expect(frame).toContain(
      'in ONE finding under "Worth a look", written as a single line that begins "Run settings:"'
    )
    // Each doubt names its setting by tag, which is what the pilots' release counts by.
    expect(frame).toContain('each doubt starting with the tag of the setting it doubts ("[S3] …")')
    // The counter-case stays a finding: the reviewer still judges whether the model follows the settings.
    expect(frame).toContain('A model that departs from one')
    expect(frame).toContain('is a finding of its own, in the group it deserves')
  })
})

describe('review_model in a batch run', () => {
  const posted: unknown[] = []
  const dossierOf = async (frame: ToolCtx['reviewFrame']): Promise<string> => {
    let dossier = ''
    posted.length = 0
    const ctx: ToolCtx = {
      api: async (method, path, body) => {
        if (method === 'POST' && path === '/api/v1/provenance/review') posted.push(body)
        if (method === 'POST') return { id: 'new-review' }
        if (path.startsWith('/api/v1/study')) return { goal: PROFILE.purpose }
        if (path.startsWith('/api/v1/provenance/review')) return []
        return { ok: true }
      },
      ui: async () => ({}),
      activeDb: 'demo-model',
      reviewFrame: frame,
      review: async (o) => (
        (dossier = o.dossier),
        { text: '[F0] No findings.', outcome: 'ok', reasoning_chars: 0, attempts: 1, ms: 1 }
      )
    }
    await TOOL_BY_NAME.review_model.run({}, ctx)
    return dossier
  }
  const policy = batchPolicy(
    {
      api: async () => ({ status: 200, body: {} }),
      taskId: 't-1',
      attemptId: 'a-1',
      rules: { rev: 1, rules: [{ id: 'R1', text: 'Packaging always has its own process.' }], skills: [] },
      family: null,
      knowledge: true,
      sharePrecedents: true
    },
    PROFILE
  )

  it('tells the reviewer what the run settled, right after the goal and scope it qualifies', async () => {
    expect(policy.reviewFrame).toEqual(
      reviewFrame(PROFILE, [{ id: 'R1', text: 'Packaging always has its own process.' }])
    )
    const dossier = await dossierOf(policy.reviewFrame)
    const at = dossier.indexOf('SET BY THE RUN, NOT BY THIS MODEL')
    expect(at).toBeGreaterThan(dossier.indexOf('GOAL & SCOPE:'))
    expect(at).toBeLessThan(dossier.indexOf('HEALTH CHECK:'))
    expect(dossier).toContain('- [S11] Fixed rule R1: Packaging always has its own process.')
  })

  it('logs what each tag named with the review, so its tags stay readable when the profile changes', async () => {
    await dossierOf(policy.reviewFrame)
    expect(posted).toHaveLength(1)
    expect(posted[0]).toMatchObject({
      database: 'demo-model',
      frame_tags: { S1: 'Goal', S6: 'Impact methods', S11: 'Fixed rule R1' }
    })
  })

  it('a work order hands in no profile, so its reviews are told nothing about settings', () => {
    // It changes a model that may predate the profile, and leaves alone what it was not sent for.
    const forWorkOrder = batchPolicy(
      {
        api: async () => ({ status: 200, body: {} }),
        taskId: 't-1',
        attemptId: 'a-1',
        rules: { rev: 1, rules: [], skills: [] },
        family: null,
        knowledge: true,
        sharePrecedents: true
      },
      null
    )
    expect(forWorkOrder.reviewFrame).toBeUndefined()
    expect(forWorkOrder.rules).toBe(policy.rules)
  })

  it('a review outside a batch run reads as before', async () => {
    const chat = await dossierOf(undefined)
    expect(chat).not.toMatch(/SET BY THE RUN|batch run/)
    expect(chat).toContain('GOAL & SCOPE:')
    expect(posted[0]).not.toHaveProperty('frame_tags')
  })
})

describe('a work order’s reviews', () => {
  const deps = {
    api: async () => ({ status: 200, body: { datasets: [], whole: true } }),
    taskId: 't-1',
    attemptId: 'a-1',
    rules: { rev: 2, rules: ['A rule made after the model was built.'], skills: [] },
    family: null,
    knowledge: true,
    sharePrecedents: true
  } as Parameters<typeof batchPolicy>[0]

  it('are told the settings the model was built under, never those of the order’s own run', () => {
    const rules = [{ id: 'R1', text: 'Packaging always has its own process.' }]
    const policy = batchPolicy(deps, null, true, { profile: PROFILE, rules })
    expect(policy.reviewFrame).toEqual(reviewFrame(PROFILE, rules))
    expect(policy.reviewFrame?.text).not.toContain('after the model was built')
    // What only a run that builds asks of its reviewer stays with that run.
    expect(policy.reviewAside).toBeUndefined()
    expect(policy.reviewReference).toBeUndefined()
  })

  it('are told nothing of settings when the model’s record names none', () => {
    expect(batchPolicy(deps, null, true, null).reviewFrame).toBeUndefined()
  })

  it('ask the backend what was opened before', async () => {
    expect(await batchPolicy(deps, null).reviewPast?.opened()).toEqual({ datasets: [], whole: true })
  })
})
