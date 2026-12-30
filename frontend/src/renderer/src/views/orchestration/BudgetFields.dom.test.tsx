import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { ProfileBody } from './api'
import BudgetFields from './BudgetFields'

const MODELS = [
  { id: 'anthropic/claude-opus-5.6', label: 'Opus 5.6 (Claude)' },
  { id: 'anthropic/claude-sonnet-5.6', label: 'Sonnet 5.6 (Claude)' }
]

const draft = {
  roles: { classify: '', pilot: 'anthropic/claude-opus-5.5', follower: 'claude-sonnet-5-5', review: '' },
  cost_cap_per_product_usd: { pilot: 5, follower: 2 },
  budget_usd: 0,
  concurrency: 1
} as unknown as ProfileBody

describe('the model per role of a profile', () => {
  it('shows a retired choice as the successor the run takes, and Default clears it', async () => {
    const apply = vi.fn(async () => {})
    render(<BudgetFields draft={draft} offered={MODELS} edit={vi.fn()} apply={apply} />)
    const pilot = screen.getByLabelText('Pilot models model')
    expect(pilot).toHaveProperty('value', 'anthropic/claude-opus-5.6')
    // The id of another provider's route runs on this one's default, and reads so.
    expect(screen.getByLabelText('Following models model')).toHaveProperty('value', '')
    await userEvent.selectOptions(pilot, '')
    expect(apply).toHaveBeenCalledWith(
      expect.objectContaining({ roles: expect.objectContaining({ pilot: '' }) })
    )
  })
})
