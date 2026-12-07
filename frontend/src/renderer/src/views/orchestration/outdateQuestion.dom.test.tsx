import { describe, expect, it, vi } from 'vitest'
import { fireEvent, screen, waitFor, within } from '@testing-library/react'

import { renderWithPrism } from '../../test/render'
import ProfileTab from './ProfileTab'
import RulesTab from './RulesTab'

/**
 * A profile or rule change that would make models outdated is refused by the backend with their count; the
 * page asks, writes it again with `confirm` only when the person goes ahead, and on Cancel shows what is
 * stored again. A change that outdates nothing is written without a question.
 */
const B = '/api/v1/orchestration'
const REFUSED = {
  status: 409,
  body: {
    error: {
      code: 'revision_outdates_models',
      message:
        'Changing the fixed rules (R1 added) makes 731 accepted models and 269 waiting models outdated: they were built on the earlier one.',
      hint: 'A new run rebuilds them. Send the change again with confirm to go ahead, or keep the current one.',
      details: { accepted: 731, waiting: 269, change: 'the fixed rules (R1 added)' }
    }
  }
}
const RULES = { rev: 1, skills: [], rules: [], history: [{ rev: 1, created_at: '2026-12-05T18:00:00Z' }] }

function rules(write: (body: unknown) => unknown): void {
  renderWithPrism(<RulesTab portfolioId="pf" />, {
    routes: {
      [`GET ${B}/portfolios/pf/rules`]: RULES,
      [`POST ${B}/portfolios/pf/rules`]: write,
      'GET /api/v1/ai/skills': { skills: [] }
    }
  })
}

async function addRule(text: string): Promise<void> {
  fireEvent.click(await screen.findByRole('button', { name: 'Rule' }))
  const line = await screen.findByLabelText('Rule 1')
  fireEvent.change(line, { target: { value: text } })
  fireEvent.blur(line)
}

describe('a rule change that makes models outdated', () => {
  it('asks with the count and writes again with confirm when the person goes ahead', async () => {
    const write = vi.fn((body: unknown) =>
      (body as { confirm: boolean }).confirm ? { rev: 2, created: true, outdated: 1000 } : REFUSED
    )
    rules(write)
    await addRule('Aerosols: propellant from dataset X')
    const dialog = await screen.findByRole('dialog', { name: 'Make models outdated?' })
    // Worded from the details: the hint speaks to an API client, and the buttons say it here.
    within(dialog).getByText(
      'Changing the fixed rules (R1 added) makes 731 accepted models and 269 waiting models outdated: they ' +
        'were built on the earlier one. A new run rebuilds them.'
    )
    expect(dialog.textContent).not.toContain('confirm')
    fireEvent.click(screen.getByRole('button', { name: 'Change and outdate' }))
    await waitFor(() => expect(write).toHaveBeenCalledTimes(2))
    expect(write.mock.calls[1][0]).toMatchObject({
      rules: [{ text: 'Aerosols: propellant from dataset X' }],
      confirm: true
    })
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  })

  it('on Cancel writes nothing and shows the stored rules again', async () => {
    const write = vi.fn(() => REFUSED)
    rules(write)
    await addRule('Aerosols: propellant from dataset X')
    await screen.findByRole('dialog', { name: 'Make models outdated?' })
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(screen.queryByLabelText('Rule 1')).toBeNull())
    expect(write).toHaveBeenCalledTimes(1)
  })

  it('shows any other failure as the error it is', async () => {
    rules(() => ({
      status: 400,
      body: { error: { code: 'rules_invalid', message: 'A rule is a line of text.' } }
    }))
    await addRule('x')
    expect(await screen.findByText('A rule is a line of text.')).toBeTruthy()
    expect(screen.queryByRole('dialog')).toBeNull()
  })
})

describe('a profile change that makes models outdated', () => {
  const body = {
    purpose: '',
    background: { database: 'bg' },
    methods: [],
    method_family: '',
    functional_unit: { primary: '1 piece as sold', secondary: '' },
    boundary: 'cradle-to-grave',
    stages: ['use'],
    electricity: '',
    transport_defaults: { distribution_km: 300, mode: '' },
    country_of_sale: '',
    allowed_sources: ['product data'],
    web_research: false,
    roles: { classify: '', pilot: '', follower: '', review: '' },
    concurrency: 4,
    budget_usd: 50,
    cost_cap_per_product_usd: { pilot: 4, follower: 1.5 },
    done: { methods_computed: 'all', health_errors: 0, review: 'required' }
  }

  const refused = (change: string): typeof REFUSED => ({
    ...REFUSED,
    body: {
      error: {
        ...REFUSED.body.error,
        message: `Changing ${change} makes 3 accepted models outdated: they were built on the earlier one.`,
        details: { accepted: 3, waiting: 0, change }
      }
    }
  })
  const profile = (write: () => unknown): unknown =>
    renderWithPrism(<ProfileTab portfolioId="pf" />, {
      routes: {
        [`GET ${B}/portfolios/pf/profile`]: { rev: 1, body, history: [], warnings: [] },
        [`POST ${B}/portfolios/pf/profile`]: write,
        'GET /api/v1/databases': [],
        'GET /api/v1/lcia/families': { families: [] }
      }
    })

  it('on Cancel puts the stored value back into the field', async () => {
    const write = vi.fn(() => refused('the purpose'))
    profile(write)
    const purpose = (await screen.findByLabelText('Purpose')) as HTMLTextAreaElement
    fireEvent.change(purpose, { target: { value: 'A label claim.' } })
    fireEvent.blur(purpose)
    const dialog = await screen.findByRole('dialog', { name: 'Make models outdated?' })
    expect(dialog.textContent).toContain('Changing the purpose makes 3 accepted models outdated')
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(purpose.value).toBe(''))
    expect(write).toHaveBeenCalledTimes(1)
  })

  it('on Cancel puts the stored stages back, though that field keeps its own text while it is edited', async () => {
    const write = vi.fn(() => refused('the life-cycle stages'))
    profile(write)
    const stages = (await screen.findByLabelText('Life-cycle stages')) as HTMLInputElement
    fireEvent.change(stages, { target: { value: 'use, end of life' } })
    fireEvent.blur(stages)
    await screen.findByRole('dialog', { name: 'Make models outdated?' })
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    await waitFor(() =>
      expect((screen.getByLabelText('Life-cycle stages') as HTMLInputElement).value).toBe('use')
    )
    expect(write).toHaveBeenCalledTimes(1)
  })
})
