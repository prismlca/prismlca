import { describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import ReadDiffDialog from './ReadDiffDialog'
import type { ReportSection } from '../../lib/report/model'

const section = {
  id: 's1',
  kind: 'prose',
  title: 'Discussion',
  text: 'The fourth wording.',
  revisions: [
    { text: 'The third wording.', at: '2026-11-28T18:30:00+00:00', by: { by: 'author' } },
    { text: 'The second wording.', at: '2026-11-28T18:10:00+00:00', by: { by: 'model', name: 'writer-x' } },
    { text: 'The first wording.', at: '2026-11-28T18:00:00+00:00' }
  ]
} as unknown as ReportSection

describe('the earlier wordings of a chapter, in the dialog', () => {
  it('lists every earlier wording and puts back the one that was picked', () => {
    const onPutBack = vi.fn()
    render(
      <ReadDiffDialog
        diff={{ section, before: 'The third wording.', kind: 'previous' }}
        onClose={() => {}}
        onPutBack={onPutBack}
        onMarkRead={() => {}}
      />
    )
    const picker = screen.getByLabelText('Earlier wording') as HTMLSelectElement
    expect(Array.from(picker.options).map((o) => o.textContent)).toEqual([
      expect.stringMatching(/by you · 3 words · “The third wording\.”$/),
      expect.stringMatching(/by the assistant \(writer-x\) · 3 words · “The second wording\.”$/),
      expect.stringMatching(/· 3 words · “The first wording\.”$/)
    ])
    // Newest first, and that is the one compared until another is picked.
    expect(document.querySelector('.rsec-worddiff')?.textContent).toContain('third')
    fireEvent.change(picker, { target: { value: '1' } })
    expect(document.querySelector('.rsec-worddiff')?.textContent).toContain('second')
    fireEvent.click(screen.getByText('Put it back'))
    expect(onPutBack).toHaveBeenCalledWith('The second wording.')
  })

  it('needs no picker for a single earlier wording', () => {
    const one = { ...section, revisions: [section.revisions![2]] } as ReportSection
    const onPutBack = vi.fn()
    render(
      <ReadDiffDialog
        diff={{ section: one, before: 'The first wording.', kind: 'previous' }}
        onClose={() => {}}
        onPutBack={onPutBack}
        onMarkRead={() => {}}
      />
    )
    expect(screen.queryByLabelText('Earlier wording')).toBeNull()
    fireEvent.click(screen.getByText('Put it back'))
    expect(onPutBack).toHaveBeenCalledWith('The first wording.')
  })

  it('still shows what moved since the approval, with no wording to pick', () => {
    render(
      <ReadDiffDialog
        diff={{ section, before: 'What was approved.', kind: 'reviewed' }}
        onClose={() => {}}
        onPutBack={() => {}}
        onMarkRead={() => {}}
      />
    )
    expect(screen.queryByLabelText('Earlier wording')).toBeNull()
    expect(screen.getByText('Approve again')).toBeTruthy()
    expect(document.querySelector('.rsec-worddiff')?.textContent).toContain('approved')
  })
})
