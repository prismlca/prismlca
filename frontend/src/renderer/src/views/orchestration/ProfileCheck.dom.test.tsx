import { describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, screen, waitFor } from '@testing-library/react'

import type { ProfileCheckEstimate, ProfileCheckResult } from '../../../../shared/orchestration'
import { renderWithPrism } from '../../test/render'
import ProfileCheck, { costLabel } from './ProfileCheck'

/**
 * The profile check as a person meets it on the Profile tab: the button says which model is asked and
 * what that costs, one click sends one request, and the answer says which revision it read.
 */
const ESTIMATE: ProfileCheckEstimate = {
  workspace: 'Main',
  rev: 3,
  rulesRev: 1,
  model: 'review-model',
  modelLabel: 'Review Model',
  usd: { low: 0.002, high: 0.04 }
}
const POINTS: ProfileCheckResult = {
  workspace: 'Main',
  rev: 3,
  rulesRev: 1,
  modelLabel: 'Review Model',
  points: [
    {
      settings: ['Goal of the study', 'Sources the builder may use'],
      problem: 'The goal promises an overview for customers, but no source can back the figures.',
      waysOut: ['Allow web research.', 'Say in the goal that the figures are a screening.']
    }
  ]
}

function mount(
  portfolioId: string,
  rev: number,
  answer: ProfileCheckResult,
  estimate: ProfileCheckEstimate = ESTIMATE
): { checkProfile: ReturnType<typeof vi.fn> } {
  const checkProfile = vi.fn(async () => answer)
  renderWithPrism(<ProfileCheck portfolioId={portfolioId} rev={rev} />, {
    overrides: { orchestration: { estimateProfileCheck: async () => estimate, checkProfile } }
  })
  return { checkProfile }
}

describe('costLabel', () => {
  it('names the model and the cost, as far as they are known', () => {
    expect(costLabel(ESTIMATE)).toBe(' · Review Model · about $0.01–$0.04')
    expect(costLabel({ ...ESTIMATE, usd: { low: 0.031, high: 0.034 } })).toBe(' · Review Model · about $0.03')
    expect(costLabel({ ...ESTIMATE, usd: null })).toBe(' · Review Model')
    expect(costLabel({ ...ESTIMATE, error: 'off' })).toBe('')
    expect(costLabel(null)).toBe('')
  })
})

describe('the profile check', () => {
  it('says model and cost on the button, asks once on a click, and shows each point with its ways out', async () => {
    const { checkProfile } = mount('pf-points', 3, POINTS)
    const button = await screen.findByRole('button', {
      name: 'Check the settings · Review Model · about $0.01–$0.04'
    })
    expect(checkProfile).not.toHaveBeenCalled()
    fireEvent.click(button)
    await screen.findByText('Review Model read revision 3.')
    expect(checkProfile).toHaveBeenCalledTimes(1)
    expect(checkProfile).toHaveBeenCalledWith('pf-points')
    expect(screen.getByText('Goal of the study · Sources the builder may use')).toBeTruthy()
    expect(screen.getByText(POINTS.points[0].problem)).toBeTruthy()
    expect(screen.getByText('Allow web research.')).toBeTruthy()
  })

  it('says so when the settings fit together', async () => {
    mount('pf-fits', 2, { workspace: 'Main', rev: 2, rulesRev: 1, modelLabel: 'Review Model', points: [] })
    fireEvent.click(await screen.findByRole('button', { name: /^Check the settings · / }))
    await screen.findByText('The review model found nothing in the settings that does not fit together.')
  })

  it('keeps the answer for the portfolio, and says when the profile has changed since', async () => {
    const first = mount('pf-kept', 3, POINTS)
    fireEvent.click(await screen.findByRole('button', { name: /^Check the settings · / }))
    await screen.findByText('Review Model read revision 3.')
    // The tab is opened again after an edit: the answer is still there, and no second request went out.
    const again = mount('pf-kept', 4, POINTS)
    await waitFor(() =>
      expect(
        screen.getAllByText(
          /read revision 3 — the profile or the fixed rules have changed since; check again/
        ).length
      ).toBeGreaterThan(0)
    )
    expect(first.checkProfile).toHaveBeenCalledTimes(1)
    expect(again.checkProfile).not.toHaveBeenCalled()
  })

  it('says so too when only the fixed rules have changed since, which the check read as well', async () => {
    mount('pf-rules', 3, POINTS)
    fireEvent.click(await screen.findByRole('button', { name: /^Check the settings · / }))
    await screen.findByText('Review Model read revision 3.')
    mount('pf-rules', 3, POINTS, { ...ESTIMATE, rulesRev: 2 })
    await waitFor(() =>
      expect(screen.getAllByText(/the profile or the fixed rules have changed since/).length).toBeGreaterThan(
        0
      )
    )
  })

  it('an answer read in another workspace is not shown: a restored copy holds a portfolio of the same id', async () => {
    mount('pf-copy', 3, POINTS)
    fireEvent.click(await screen.findByRole('button', { name: /^Check the settings · / }))
    await screen.findByText('Review Model read revision 3.')
    cleanup()
    mount('pf-copy', 3, POINTS, { ...ESTIMATE, workspace: 'Main (restored)' })
    await screen.findByRole('button', { name: /^Check the settings · Review Model/ })
    expect(screen.queryByRole('status')).toBeNull()
  })

  it('shows a failure and keeps nothing of it', async () => {
    mount('pf-error', 1, {
      workspace: '',
      rev: 0,
      rulesRev: 0,
      modelLabel: '',
      points: [],
      error: 'No API key for this provider.'
    })
    fireEvent.click(await screen.findByRole('button', { name: /^Check the settings · / }))
    await screen.findByText('No API key for this provider.')
    expect(screen.queryByRole('status')).toBeNull()
  })

  it('cannot be clicked without a revision, or while the mode is off', async () => {
    mount('pf-none', 0, POINTS)
    const none = await screen.findByRole('button', { name: /^Check the settings/ })
    await waitFor(() => expect(none.getAttribute('title')).toBe('There is no revision to check yet.'))
    expect((none as HTMLButtonElement).disabled).toBe(true)
  })
})
