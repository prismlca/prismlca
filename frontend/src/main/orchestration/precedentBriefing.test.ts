import { describe, expect, it } from 'vitest'

import { copiedInProgress } from './precedentBriefing'
import type { Briefing } from './runRecords'

const precedent = {
  binding_id: 'b-0',
  database: 'Pilot',
  product_id: 'p-0',
  product: 'Pilot',
  family: 'bars',
  state: 'needs_review',
  near_duplicate: false
}
const brief = (over: Partial<Briefing>): Briefing =>
  ({ start: { strategy: 'copy', reason: 'released pilot', precedent }, ...over }) as Briefing

describe('copiedInProgress', () => {
  it('names the copied model only while this one is built from it', () => {
    expect(copiedInProgress(brief({}))?.product_id).toBe('p-0')
    expect(
      copiedInProgress(brief({ start: { strategy: 'new', reason: 'discarded', precedent } }))
    ).toBeUndefined()
    expect(copiedInProgress(brief({ start: undefined }))).toBeUndefined()
    expect(copiedInProgress(brief({ outdated: 'the profile changed' }))).toBeUndefined()
    expect(copiedInProgress(brief({ work_order: {} as Briefing['work_order'] }))).toBeUndefined()
    expect(copiedInProgress(brief({ revision: {} as Briefing['revision'] }))).toBeUndefined()
  })
})
