import { describe, expect, it, vi } from 'vitest'
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'

import type { PilotChoice, RunPreview } from '../../../../shared/orchestration'
import { renderWithPrism } from '../../test/render'
import BuildDialog from './BuildDialog'
import { useBuildRun } from './useBuildRun'

/**
 * The start dialog of a batch run with its pilots to change by hand: every change is planned anew before the run
 * can be started, and the run starts with exactly the choice the dialog shows.
 */
const product = (id: string, name: string) => ({ id, name, key: id.toUpperCase(), size: null })
const SHAMPOO = {
  family: 'Shampoo',
  suggested: ['s1'],
  products: [product('s1', 'Mild'), product('s2', 'Kids'), product('s3', 'Repair'), product('s4', 'Family')]
}
const NAMES = new Map(SHAMPOO.products.map((p) => [p.id, p.name]))

/** What the backend answers: the chosen pilots, else the suggested one. */
function planned(choice: PilotChoice[], suggested = SHAMPOO.suggested): RunPreview {
  const ids = choice[0]?.product_ids ?? suggested
  return {
    products: 4,
    workers: 4,
    budgetUsd: 50,
    capUsd: 4,
    surchargeUsd: 0.4,
    overrunUsd: 1.6,
    dearestUsd: 0,
    requests: 0,
    followerCapUsd: 2,
    pilots: ids.map((id) => ({
      product_id: id,
      product: NAMES.get(id)!,
      family: 'Shampoo',
      reason: suggested.includes(id) ? 'Most complete.' : 'Chosen by you.'
    })),
    followers: 4 - ids.length,
    families: [{ ...SHAMPOO, suggested }],
    maxPilots: 3
  }
}

function Host(): JSX.Element {
  const build = useBuildRun('pf', { started: () => undefined, failed: () => undefined })
  return (
    <>
      <button onClick={() => void build.ask(['s1', 's2', 's3', 's4'])}>Ask</button>
      <BuildDialog build={build} />
    </>
  )
}

type Preview = (pf: string, ids: string[], choice?: PilotChoice[]) => Promise<RunPreview>

async function open(
  previewRun: Preview
): Promise<{ dialog: HTMLElement; startRun: ReturnType<typeof vi.fn> }> {
  const startRun = vi.fn(async () => ({ runId: 'r' }))
  renderWithPrism(<Host />, { overrides: { orchestration: { previewRun, startRun } } })
  fireEvent.click(screen.getByText('Ask'))
  const dialog = await screen.findByRole('dialog', { name: 'Build models for 4 products?' })
  fireEvent.click(within(dialog).getByRole('button', { name: 'Choose the pilots yourself' }))
  return { dialog, startRun }
}

const click = (dialog: HTMLElement, name: string): void => {
  fireEvent.click(within(dialog).getByRole('button', { name }))
}
const pick = (dialog: HTMLElement, field: string, typed: string): void => {
  const box = within(dialog).getByRole('combobox', { name: field })
  fireEvent.change(box, { target: { value: typed } })
  fireEvent.mouseDown(within(dialog).getAllByRole('option')[0])
}

describe('choosing the pilots of a run', () => {
  it('swaps a pilot, says what the run would do then, and starts it with that choice', async () => {
    const previewRun = vi.fn<Preview>(async (_pf, _ids, choice = []) => planned(choice))
    const { dialog, startRun } = await open(previewRun)
    click(dialog, 'Swap Mild')
    pick(dialog, 'Product instead of Mild', 'S4')
    await waitFor(() => expect(dialog.textContent).toContain('one pilot first (Family)'))
    expect(dialog.textContent).toContain('Why this one: Chosen by you.')
    click(dialog, 'Build models')
    expect(startRun).toHaveBeenCalledWith(
      'pf',
      ['s1', 's2', 's3', 's4'],
      [{ family: 'Shampoo', product_ids: ['s4'] }],
      { products: 4, pilots: ['s4'] }
    )
  })

  it('adds a pilot, takes one out and goes back to the suggestion', async () => {
    const previewRun = vi.fn<Preview>(async (_pf, _ids, choice = []) => planned(choice))
    const { dialog, startRun } = await open(previewRun)
    // The only pilot of a family stays: it can be swapped, not taken out.
    expect(within(dialog).queryByRole('button', { name: 'Take out Mild' })).toBeNull()
    click(dialog, 'Add a pilot to Shampoo')
    pick(dialog, 'Another pilot of Shampoo', 'kid')
    await waitFor(() => expect(dialog.textContent).toContain('2 pilots first (Mild, Kids)'))
    click(dialog, 'Take out Mild')
    await waitFor(() => expect(dialog.textContent).toContain('one pilot first (Kids)'))
    click(dialog, 'Back to the suggestion for Shampoo')
    await waitFor(() => expect(dialog.textContent).toContain('one pilot first (Mild)'))
    click(dialog, 'Build models')
    expect(startRun).toHaveBeenCalledWith('pf', expect.anything(), [], { products: 4, pilots: ['s1'] })
  })

  it('cannot be confirmed while a change is planned, and plans anew when one is refused', async () => {
    let refuse: (p: RunPreview) => void = () => undefined
    let released = false
    const previewRun = vi.fn<Preview>((_pf, _ids, choice = []) =>
      choice.length
        ? new Promise((resolve) => (refuse = resolve))
        : Promise.resolve(released ? { ...planned([]), pilots: [], followers: 4, families: [] } : planned([]))
    )
    const { dialog, startRun } = await open(previewRun)
    click(dialog, 'Swap Mild')
    pick(dialog, 'Product instead of Mild', 'Repair')
    const build = within(dialog).getByRole<HTMLButtonElement>('button', { name: 'Build models' })
    expect(build.disabled).toBe(true)
    released = true
    await act(async () => refuse({ ...planned([]), error: '“Shampoo” was released meanwhile.' }))
    expect(within(dialog).getByRole('alert').textContent).toContain('released meanwhile')
    // Not the plan from before: what the run would do now.
    expect(dialog.textContent).toContain('All 4 products belong to families released before')
    expect(build.disabled).toBe(false)
    click(dialog, 'Build models')
    expect(startRun).toHaveBeenCalledWith('pf', expect.anything(), [], { products: 4, pilots: [] })
  })

  it('closes when nothing can be planned any more', async () => {
    let gone = false
    const { dialog } = await open(async (_pf, _ids, choice = []) =>
      gone ? { ...planned([]), error: 'The backend is gone.' } : planned(choice)
    )
    gone = true
    click(dialog, 'Swap Mild')
    pick(dialog, 'Product instead of Mild', 'Repair')
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  })

  it('gives a family a pilot where the profile builds none, and takes it out again', async () => {
    const { dialog } = await open(async (_pf, _ids, choice = []) => planned(choice, []))
    expect(dialog.textContent).toContain('No pilot: its products are all built at once.')
    click(dialog, 'Add a pilot to Shampoo')
    pick(dialog, 'Another pilot of Shampoo', 'kids')
    await waitFor(() => expect(dialog.textContent).toContain('one pilot first (Kids)'))
    click(dialog, 'Take out Kids')
    await waitFor(() => expect(dialog.textContent).toContain('No pilot: its products are all built at once.'))
  })

  it('offers nothing to choose where every family was released before', async () => {
    const previewRun: Preview = async () => ({ ...planned([]), pilots: [], followers: 4, families: [] })
    renderWithPrism(<Host />, { overrides: { orchestration: { previewRun } } })
    fireEvent.click(screen.getByText('Ask'))
    await screen.findByRole('dialog')
    expect(screen.queryByRole('button', { name: 'Choose the pilots yourself' })).toBeNull()
  })
})
