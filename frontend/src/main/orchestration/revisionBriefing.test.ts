/**
 * What the worker of a pilot sent back is told: the note and its limits, the changed entries and how each is answered,
 * and nothing of the older blocks that would say something else about the same model.
 */
import { describe, expect, it } from 'vitest'
import { briefingText, type ModelNow } from './briefing'
import { changedEntriesBlock, revisionBlock, type ChangedEntry, type Revision } from './revisionBriefing'
import type { Briefing, PreviousAttempt } from './runRecords'

const revision = (over: Partial<Revision> = {}): Revision => ({
  note: 'The bottle is PET, not HDPE.',
  after: 1,
  spent: 1,
  complete: true,
  entries: [],
  ...over
})

const corrected: ChangedEntry = {
  id: 'K-0008',
  version: 2,
  topic: 'Shampoo fill plant electricity',
  statement: 'Filling takes 0.05 kWh per kg.',
  used: 1,
  was: 'Filling takes 0.5 kWh per kg.',
  how: 'electricity of Filling',
  withdrawn: null
}
const withdrawn: ChangedEntry = {
  ...corrected,
  id: 'K-0011',
  version: 1,
  topic: 'Cap mass',
  was: 'Caps weigh 9 g.',
  how: null,
  withdrawn: 'Read from the wrong label.'
}

const attempt: PreviousAttempt = {
  id: 'a-1',
  n: 1,
  turn_id: 'orc-1',
  state: 'ended',
  outcome: 'answered',
  finish_status: 'done',
  finish: { summary: 'Built from the product data.' },
  gate_report: null,
  answers: [],
  inherited: false
}
const now: ModelNow = { processes: [], links: 0, backgroundLinks: 0, reference: [], parameters: [] }
const briefing = (r: Revision, sources?: string[]): Briefing => ({
  run: { id: 'r', title: 'December', settings: {} },
  task: { id: 't', attempts: 1, chat_id: 'c' },
  product: { id: 'p', key: null, revision: 'rev', fields: { name: 'Shampoo' }, provenance: {} },
  profile: { rev: 1, body: sources ? { allowed_sources: sources } : {} },
  rules: { rev: 1, rules: [], skills: [] },
  family: { key: 'Shampoo', path: ['Shampoo'] },
  knowledge: [],
  previous_attempt: attempt,
  role: 'pilot',
  revision: r
})
const text = (r: Revision, sources?: string[]): string =>
  briefingText(briefing(r, sources), { model: 'Shampoo', capUsd: 3, modelNow: now, audit: [] })

describe('the briefing of a pilot sent back', () => {
  it('gives the note, its limits, and the model as it stands before what the last attempt left', () => {
    const out = text(revision())
    expect(out).toContain('You are revising the life-cycle model of ONE product')
    expect(out).toContain('Their note: The bottle is PET, not HDPE.')
    expect(out).toContain('The note does not override the product data, the profile or the fixed rules')
    expect(out.indexOf('<model_now>')).toBeLessThan(out.indexOf('<revision>'))
    expect(out.indexOf('<revision>')).toBeLessThan(out.indexOf('<previous_attempt'))
    expect(out).not.toContain('<changed_entries>')
  })

  it('sends the worker to correct an entry only where the knowledge base is its source', () => {
    expect(text(revision())).toContain('knowledge_replace')
    expect(text(revision(), ['product data'])).not.toContain('knowledge_replace')
  })

  it('without a note asks for nothing but the changed entries', () => {
    const out = text(revision({ note: null, entries: [corrected] }))
    expect(out).toContain('They asked for nothing else.')
    expect(out).toContain('<changed_entries>')
    expect(out).not.toContain('Their note:')
  })

  it('has a model that was never completed completed', () => {
    const block = revisionBlock(revision({ complete: false }), true)
    expect(block).toContain('The model was never completed')
    expect(block).not.toContain('Everything else in the model stays as it is')
  })

  it('lists each changed entry as it was used and as it stands', () => {
    const block = changedEntriesBlock([corrected, withdrawn])
    expect(block).toContain('K-0008 (v2) Shampoo fill plant electricity: Filling takes 0.05 kWh per kg.')
    expect(block).toContain(
      'Before, your model used v1 (electricity of Filling): Filling takes 0.5 kWh per kg.'
    )
    expect(block).toContain('K-0011 (v1) Cap mass was withdrawn. Why: Read from the wrong label.')
  })
})
