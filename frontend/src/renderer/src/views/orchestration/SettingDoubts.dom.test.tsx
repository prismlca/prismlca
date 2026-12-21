import { describe, expect, it } from 'vitest'
import { fireEvent, render, screen, within } from '@testing-library/react'

import type { SettingDoubtsSummary } from '../../../../shared/orchestration'
import SettingDoubts from './SettingDoubts'

/**
 * Above the families of the pilots' release: what the pilots' reviewers doubted about the run's settings,
 * one row per setting with the number of pilots that doubted it, opened to the reviewers' words. Doubts tied
 * to no setting and pilots whose review was not read are listed apart, never as "no doubt".
 */
const who = (task_id: string, product: string, family = 'Shampoo') => ({ task_id, product, family })

const DOUBTS: SettingDoubtsSummary = {
  pilots: 4,
  read: 3,
  settings: [
    {
      name: 'Goal',
      tags: ['S1'],
      pilots: [
        {
          ...who('t1', 'Shampoo Repair'),
          doubts: [{ text: 'a public overview from estimated recipes', also: [] }]
        },
        { ...who('t2', 'Liquid soap', 'Soap'), doubts: [{ text: 'too strong for screening data', also: [] }] }
      ]
    },
    {
      name: 'System boundary',
      tags: ['S3'],
      pilots: [
        {
          ...who('t1', 'Shampoo Repair'),
          doubts: [{ text: 'cradle-to-gate leaves out the hot water', also: ['Distribution'] }]
        }
      ]
    },
    {
      name: 'Distribution',
      tags: ['S10'],
      pilots: [
        {
          ...who('t1', 'Shampoo Repair'),
          doubts: [{ text: 'cradle-to-gate leaves out the hot water', also: ['System boundary'] }]
        }
      ]
    }
  ],
  untagged: [{ ...who('t3', 'Hand cream', 'Cream'), doubts: ['the run should report per 100 ml'] }],
  unread: [{ ...who('t4', 'Soap bar', 'Soap'), why: 'cut_off' }]
}

describe('the reviewers’ doubts at the pilots’ release', () => {
  it('counts each setting once per pilot and opens to the reviewers’ words', () => {
    render(<SettingDoubts doubts={DOUBTS} />)
    const region = screen.getByRole('region', { name: 'Doubts about the run settings' })
    expect(region.textContent).toContain('3 of 4 pilots’ reviews read')
    const goal = within(region).getByRole('button', { name: 'Doubts about Goal' })
    expect(goal.textContent).toContain('doubted in 2 of 3 pilots')
    expect(goal.getAttribute('aria-expanded')).toBe('false')
    expect(region.textContent).not.toContain('too strong for screening data')
    fireEvent.click(goal)
    expect(goal.getAttribute('aria-expanded')).toBe('true')
    expect(region.textContent).toContain('Liquid soap too strong for screening data')
    // A doubt the reviewer tagged with two settings stands under both, and says so.
    fireEvent.click(within(region).getByRole('button', { name: 'Doubts about System boundary' }))
    expect(region.textContent).toContain('cradle-to-gate leaves out the hot water (also under Distribution)')
    expect(within(region).getByRole('button', { name: 'Doubts about Distribution' }).textContent).toContain(
      'doubted in 1 of 3 pilots'
    )
  })

  it('lists doubts tied to no setting and the pilots whose review was not read', () => {
    render(<SettingDoubts doubts={DOUBTS} />)
    const region = screen.getByRole('region', { name: 'Doubts about the run settings' })
    const loose = within(region).getByRole('button', { name: 'Doubts tied to no setting' })
    expect(loose.textContent).toContain('in 1 of 3 pilots')
    fireEvent.click(loose)
    expect(region.textContent).toContain('Hand cream the run should report per 100 ml')
    expect(within(region).getByLabelText('Pilots whose review was not read').textContent).toBe(
      'Not read: Soap bar (review cut off).'
    )
  })

  it('says when no reviewer doubted a setting, and shows nothing without pilots', () => {
    const none = { pilots: 2, read: 2, settings: [], untagged: [], unread: [] }
    const { unmount } = render(<SettingDoubts doubts={none} />)
    expect(screen.getByRole('status', { name: 'Doubts about the run settings' }).textContent).toBe(
      'No reviewer of the 2 pilots doubted the run settings.'
    )
    unmount()
    // Not read is not "no doubt": with every review unread, the region names them and counts nothing.
    render(
      <SettingDoubts
        doubts={{ ...none, read: 0, unread: [{ ...who('t4', 'Soap bar'), why: 'no_review' }] }}
      />
    )
    const region = screen.getByRole('region', { name: 'Doubts about the run settings' })
    expect(region.textContent).toContain('0 of 2 pilots’ reviews read')
    expect(region.textContent).toContain('Not read: Soap bar (no review on record).')
    expect(region.textContent).not.toContain('No reviewer of the')
  })
})
