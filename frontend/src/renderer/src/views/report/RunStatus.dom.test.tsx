import { describe, expect, it } from 'vitest'
import { render, screen } from '@testing-library/react'
import RunStatus from './RunStatus'
import { stateCounts } from '../../lib/report/chapterStatus'

/**
 * The rail's foot while the study texts are translated: the same bar as a run or a check, and the
 * translation's own count in the line — it used to show only beside the button, in a group the author
 * may have closed.
 */
const idle = {
  writingAll: null,
  lanes: {},
  writingOne: undefined,
  stage: null,
  writeSeconds: 0,
  checking: false,
  checkProgress: null,
  counts: stateCounts([]),
  unchecked: false,
  foot: null
}

describe('the foot while the study texts are translated', () => {
  it('shows a bar and the count of texts done', () => {
    render(
      <RunStatus
        {...idle}
        translating={{ note: 'Translating study texts — 3 of 7…', progress: { done: 3, total: 7 } }}
      />
    )
    const bar = screen.getByRole('progressbar', { name: 'Translating study texts' })
    expect(bar.getAttribute('aria-valuenow')).toBe('3')
    expect(bar.getAttribute('aria-valuemax')).toBe('7')
    expect(screen.getByText('Translating study texts — 3 of 7…')).toBeTruthy()
  })

  it('says what it does before the first count arrives', () => {
    render(<RunStatus {...idle} translating={{ note: null, progress: null }} />)
    expect(screen.getByRole('progressbar', { name: 'Translating study texts' })).toBeTruthy()
    expect(screen.getByText('Translating study texts…')).toBeTruthy()
  })

  it('leaves the foot to the summary when nothing runs', () => {
    render(<RunStatus {...idle} translating={null} />)
    expect(screen.queryByRole('progressbar')).toBeNull()
  })
})
