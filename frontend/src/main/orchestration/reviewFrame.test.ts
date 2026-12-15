import { describe, expect, it } from 'vitest'
import type { ToolCtx } from '../ai/tools/context'
import { TOOL_BY_NAME } from '../ai/tools/index'
import { batchPolicy } from './batchPolicy'
import { reviewFrame, settingLines } from './reviewFrame'
import type { Profile } from './runRecords'

/**
 * A reviewer inside a batch run is told what the run's profile settled for every product, so a doubt
 * about a setting is not held against the one model under review. The section is the profile itself.
 */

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

describe('settingLines', () => {
  it('names each setting the person made, in the profile’s own words', () => {
    expect(settingLines(PROFILE, [{ id: 'R1', text: 'Packaging always has its own process.' }, ''])).toEqual([
      '- Goal of the study, word for word the same in every model of the run: “Screening footprints of the range, as an overview.”',
      '- Functional unit: 1 piece as sold; also reported 100 ml',
      '- System boundary: cradle-to-grave',
      '- Life-cycle stages: materials, packaging',
      '- Background database: background 3.x',
      '- Impact methods: IPCC 2021 › climate change › GWP 100a',
      '- Electricity: grid mix of the country of manufacture',
      '- Country of sale, recorded as the study’s geography: DE',
      '- Sources the builder may use, and no other: product data, background database (no web research)',
      "- Distribution: 500 km by lorry, where the product's data says nothing",
      '- Fixed rule R1: Packaging always has its own process.'
    ])
  })

  it('says that distribution lies outside a boundary that ends at the gate', () => {
    expect(
      settingLines({ boundary: 'cradle-to-gate', transport_defaults: { distribution_km: 500 } })
    ).toContain('- Distribution: outside the system boundary (cradle-to-gate), so not to be modelled')
  })

  it('names a method family whose indicators are all taken, and web research where it is allowed', () => {
    const lines = settingLines({
      method_family: 'EF v3.1',
      allowed_sources: ['product data', 'web research'],
      web_research: true
    })
    expect(lines).toContain('- Impact methods: every indicator of EF v3.1')
    expect(lines).toContain('- Sources the builder may use, and no other: product data, web research')
  })

  it('hands over a rule in full, as the builder gets it', () => {
    const rule = 'y'.repeat(1900)
    expect(settingLines({ purpose: 'x' }, [rule]).at(-1)).toBe(`- Fixed rule 1: ${rule}`)
  })
})

describe('reviewFrame', () => {
  it('keeps a doubt about a setting apart from a model that departs from one', () => {
    const frame = reviewFrame(PROFILE)
    expect(frame).toMatch(/^SET BY THE RUN, NOT BY THIS MODEL: /)
    // A doubt about a setting keeps an id, so its outcome and the report still carry it, but only one,
    // and never among the grave ones.
    expect(frame).toContain('never under "Blocking" or "Should fix"')
    // One short line: the review log keeps a finding's first line, and the review page shows that.
    expect(frame).toContain(
      'in ONE finding under "Worth a look", written as a single line that begins "Run settings:"'
    )
    // The counter-case stays a finding: the reviewer still judges whether the model follows the settings.
    expect(frame).toContain('A model that departs from one')
    expect(frame).toContain('is a finding of its own, in the group it deserves')
  })
})

describe('review_model in a batch run', () => {
  const dossierOf = async (frame: string | undefined): Promise<string> => {
    let dossier = ''
    const ctx: ToolCtx = {
      api: async (method, path) => {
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
    expect(policy.reviewFrame).toBe(
      reviewFrame(PROFILE, [{ id: 'R1', text: 'Packaging always has its own process.' }])
    )
    const dossier = await dossierOf(policy.reviewFrame)
    const at = dossier.indexOf('SET BY THE RUN, NOT BY THIS MODEL')
    expect(at).toBeGreaterThan(dossier.indexOf('GOAL & SCOPE:'))
    expect(at).toBeLessThan(dossier.indexOf('HEALTH CHECK:'))
    expect(dossier).toContain('- Fixed rule R1: Packaging always has its own process.')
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
  })
})
