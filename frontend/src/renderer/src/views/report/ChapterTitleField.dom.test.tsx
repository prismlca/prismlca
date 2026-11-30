import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import ChapterTitleField from './ChapterTitleField'

const field = (): HTMLInputElement => screen.getByRole('textbox', { name: 'Chapter title' })

describe('ChapterTitleField', () => {
  it('stores what was typed when the author leaves the field', async () => {
    const user = userEvent.setup()
    const onCommit = vi.fn(async () => true)
    render(<ChapterTitleField title="" placeholder="Interpretation" onCommit={onCommit} />)
    expect(field()).toHaveAttribute('placeholder', 'Interpretation')
    await user.type(field(), 'What it means')
    expect(onCommit).not.toHaveBeenCalled()
    await user.tab()
    expect(onCommit).toHaveBeenCalledExactlyOnceWith('What it means')
  })

  it('keeps a title being typed when the list is read again with another one', async () => {
    const user = userEvent.setup()
    const onCommit = vi.fn(async () => true)
    const { rerender } = render(<ChapterTitleField title="Results" placeholder="LCIA" onCommit={onCommit} />)
    await user.type(field(), ' in detail')
    // An agent renamed the chapter meanwhile; the page read the report again.
    rerender(<ChapterTitleField title="Impact results" placeholder="LCIA" onCommit={onCommit} />)
    expect(field()).toHaveValue('Results in detail')
    await user.tab()
    expect(onCommit).toHaveBeenCalledExactlyOnceWith('Results in detail')
  })

  it('follows a rename from outside while nothing is typed, and stores nothing on a mere visit', async () => {
    const user = userEvent.setup()
    const onCommit = vi.fn(async () => true)
    const { rerender } = render(<ChapterTitleField title="Results" placeholder="LCIA" onCommit={onCommit} />)
    await user.click(field())
    rerender(<ChapterTitleField title="Impact results" placeholder="LCIA" onCommit={onCommit} />)
    expect(field()).toHaveValue('Impact results')
    await user.tab()
    // Typed and taken back again is a visit too.
    await user.type(field(), 'x{Backspace}')
    await user.tab()
    expect(onCommit).not.toHaveBeenCalled()
  })

  it('keeps what is typed while an earlier title is still being stored, and a title that was not stored', async () => {
    const user = userEvent.setup()
    const done: Array<(ok: boolean) => void> = []
    const onCommit = vi.fn(() => new Promise<boolean>((resolve) => done.push(resolve)))
    render(<ChapterTitleField title="Results" placeholder="LCIA" onCommit={onCommit} />)
    await user.type(field(), ' A')
    await user.tab()
    // Back in the field before the first title is stored.
    await user.type(field(), 'B')
    done[0](true)
    await vi.waitFor(() => expect(onCommit).toHaveBeenCalledTimes(1))
    expect(field()).toHaveValue('Results AB')
    await user.tab()
    expect(onCommit).toHaveBeenLastCalledWith('Results AB')
    // The backend refused: the title stays in the field, and leaving it again tries once more.
    done[1](false)
    await vi.waitFor(() => expect(field()).toHaveValue('Results AB'))
    await user.click(field())
    await user.tab()
    expect(onCommit).toHaveBeenCalledTimes(3)
  })

  it('shows what was typed until the stored title has arrived', async () => {
    const user = userEvent.setup()
    let stored!: (ok: boolean) => void
    const onCommit = vi.fn(() => new Promise<boolean>((resolve) => (stored = resolve)))
    const { rerender } = render(<ChapterTitleField title="Results" placeholder="LCIA" onCommit={onCommit} />)
    await user.clear(field())
    await user.type(field(), 'Findings')
    await user.tab()
    expect(field()).toHaveValue('Findings')
    rerender(<ChapterTitleField title="Findings" placeholder="LCIA" onCommit={onCommit} />)
    stored(true)
    await vi.waitFor(() => expect(field()).toHaveValue('Findings'))
  })
})
