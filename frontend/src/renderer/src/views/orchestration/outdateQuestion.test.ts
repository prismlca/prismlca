import { describe, expect, it } from 'vitest'

import { ApiError } from '../../../../shared/backendError'
import { outdateQuestion } from './outdateQuestion'

/** The question names the way back without a run when the change allows it (the backend counts the models). */
const refused = (details: Record<string, unknown>): ApiError =>
  new ApiError('refused', 409, 'revision_outdates_models', details)

const message = (details: Record<string, unknown>): string =>
  outdateQuestion(
    refused(details),
    () => {},
    () => {}
  )?.message ?? ''

describe('the question before a change outdates models', () => {
  it('says every model can go back without a run when only the indicators changed', () => {
    expect(message({ accepted: 2, waiting: 0, change: 'the indicators', without_run: 2 })).toBe(
      'Changing the indicators makes 2 accepted models outdated: they were built on the earlier one. ' +
        'They can go back to review without AI (“Back to review…” in the review queue), or a new run rebuilds them.'
    )
  })

  it('counts those that can when the others were built on an earlier boundary as well', () => {
    expect(message({ accepted: 3, waiting: 1, change: 'the indicators', without_run: 1 })).toContain(
      '1 of them can go back to review without AI (“Back to review…” in the review queue); a new run rebuilds the others.'
    )
  })

  it('leaves it at a new run for a change only a run applies, and for a backend that does not count', () => {
    expect(message({ accepted: 2, change: 'the fixed rules (R1 added)', without_run: 0 })).toMatch(
      /A new run rebuilds them\.$/
    )
    expect(message({ accepted: 2, change: 'the fixed rules (R1 added)' })).toMatch(
      /A new run rebuilds them\.$/
    )
  })
})
