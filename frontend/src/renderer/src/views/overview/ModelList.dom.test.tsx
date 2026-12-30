import { beforeEach, describe, expect, it, vi } from 'vitest'
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { renderWithPrism } from '../../test/render'
import type { DatabaseInfo } from '../../lib/api'
import type { ConfirmSpec } from '../ConfirmDialog'

const F = '/api/v1/databases/folders'
const fg = (name: string): DatabaseInfo => ({ name, node_count: 1, read_only: false, kind: 'foreground' })
const MODELS = ['PET bottle', 'Glass bottle', 'Carton', 'Loose one'].map(fg)
const FOLDERS = [
  { id: 'deep', name: 'Deep', parent: 'glass' },
  { id: 'glass', name: 'Glass', parent: 'bottles' },
  { id: 'bottles', name: 'Bottles', parent: 'pack' },
  { id: 'food', name: 'Food' },
  { id: 'pack', name: 'Packaging' }
]
const OF = { 'PET bottle': 'bottles', 'Glass bottle': 'glass', Carton: 'pack' }

/** The list on its own, fresh: which folder is open is module state. */
async function show(options: { query?: string; routes?: Record<string, unknown> } = {}) {
  vi.resetModules()
  const { default: ModelList } = await import('./ModelList')
  const ask = vi.fn<(q: ConfirmSpec) => void>()
  const none = (): void => {}
  const cards = { onOpen: none, onInfo: none, onDuplicate: none, onExport: none, onDelete: none }
  const view = renderWithPrism(
    <ModelList models={MODELS} query={options.query ?? ''} snippets={{}} cards={cards} ask={ask} />,
    {
      routes: {
        [`GET ${F}`]: { folders: FOLDERS, of: OF, max_depth: 4 },
        [`POST ${F}`]: { id: 'new', name: 'New' },
        [`POST ${F}/move`]: {},
        [`POST ${F}/assign`]: {},
        [`POST ${F}/delete`]: {},
        ...options.routes
      } as never
    }
  )
  await screen.findByText('Packaging')
  const posted = (path: string): unknown[] =>
    view.prism.calls.filter((c) => c.method === 'POST' && c.path === `${F}${path}`).map((c) => c.body)
  return { ask, posted, user: userEvent.setup() }
}

/** The headings on show: "level name count". */
const bands = (): string[] =>
  [...document.querySelectorAll<HTMLElement>('.ov-folder')].map((g) => {
    const text = (css: string): string => g.querySelector(css)?.textContent ?? ''
    return `${Number(g.style.getPropertyValue('--ov-in')) + 1} ${text('.ov-folder-name')} ${text('.ov-folder-count')}`
  })
const cards = (): string[] => [...document.querySelectorAll('.ov-model-name')].map((n) => n.textContent ?? '')
const band = (name: string): HTMLElement =>
  screen.getByText(name, { selector: '.ov-folder-name' }).closest<HTMLElement>('.ov-folder-h')!
const card = (name: string): HTMLElement =>
  screen.getByText(name, { selector: '.ov-model-name' }).closest<HTMLElement>('.ov-model')!

const dataTransfer = { setData: () => {}, effectAllowed: '' }
function dragTo(from: HTMLElement, to: HTMLElement): void {
  fireEvent.dragStart(from, { dataTransfer })
  fireEvent.dragOver(to, { dataTransfer })
  fireEvent.drop(to, { dataTransfer })
  fireEvent.dragEnd(from, { dataTransfer })
}

beforeEach(() => vi.useRealTimers())

describe('folders inside folders', () => {
  it('open one path at a time and count what their subfolders hold', async () => {
    const { user } = await show()
    expect(bands()).toEqual(['1 Food 0', '1 Packaging 3', '1 Unsorted 1'])
    await user.click(band('Packaging'))
    await user.click(band('Bottles'))
    expect(bands()).toEqual(['1 Food 0', '1 Packaging 3', '2 Bottles 2', '3 Glass 1', '1 Unsorted 1'])
    expect(cards()).toEqual(['PET bottle', 'Carton']) // subfolders first, then a folder's own models

    await user.click(band('Food')) // beside Packaging: that path closes
    expect(bands()).toEqual(['1 Food 0', '1 Packaging 3', '1 Unsorted 1'])
    await user.click(band('Packaging'))
    expect(bands()).toContain('2 Bottles 2')
    await user.click(band('Packaging')) // and all shut stays reachable
    expect(cards()).toEqual([])
  })

  it('a search opens every path to what it found and shows nothing else', async () => {
    await show({ query: 'bottle' })
    expect(bands()).toEqual(['1 Packaging 2', '2 Bottles 2', '3 Glass 1'])
    expect(cards()).toEqual(['Glass bottle', 'PET bottle'])
  })

  it('puts the models of a folder in a block that names it, also below its subfolders', async () => {
    const { user } = await show()
    const blocks = (): string[] =>
      [...document.querySelectorAll('.ov-folder.block > .ov-folder-h .ov-folder-name, .ov-folder-under')].map(
        (n) => n.textContent ?? ''
      )
    for (const name of ['Packaging', 'Bottles']) await user.click(band(name))
    // Glass is shut: "Bottles" and "Packaging" name the models that would read as Glass's own.
    expect(blocks()).toEqual(['Bottles', 'Packaging'])
    for (const name of ['Glass', 'Deep']) await user.click(band(name))
    expect(blocks()).toEqual(['Deep', 'Glass', 'Bottles', 'Packaging'])
    await user.click(band('Unsorted'))
    expect(blocks()).toEqual(['Unsorted'])
  })

  it('names a folder once when a search hides its subfolders', async () => {
    await show({ query: 'carton' })
    expect(bands()).toEqual(['1 Packaging 1'])
    expect(document.querySelector('.ov-folder-under')).toBeNull()
    expect(band('Packaging').parentElement).toHaveClass('block')
  })

  it('"+" makes a subfolder, on every level but the last', async () => {
    const { user, posted } = await show()
    for (const name of ['Packaging', 'Bottles', 'Glass']) await user.click(band(name))
    expect(within(band('Deep')).queryByRole('button', { name: 'New subfolder' })).toBeNull()
    await user.click(within(band('Glass')).getByRole('button', { name: 'New subfolder' }))
    await user.type(screen.getByPlaceholderText('Subfolder name…'), 'Jars{Enter}')
    expect(posted('')).toEqual([{ name: 'Jars', parent: 'glass' }])
    await waitFor(() => expect(screen.queryByPlaceholderText('Subfolder name…')).toBeNull())
  })

  it('the field under the list offers every folder that can hold one, by path', async () => {
    const { user, posted } = await show()
    await user.click(screen.getByRole('button', { name: 'Folder' }))
    const inside = screen.getByRole('combobox', { name: 'Create it in' })
    expect(
      within(inside)
        .getAllByRole('option')
        .map((o) => o.textContent)
    ).toEqual(['— top level —', 'Food', 'Packaging', 'Packaging / Bottles', 'Packaging / Bottles / Glass'])
    await user.selectOptions(inside, 'Packaging / Bottles')
    await user.type(screen.getByPlaceholderText('Folder name…'), 'Jars{Enter}')
    expect(posted('')).toEqual([{ name: 'Jars', parent: 'bottles' }])
    // The place it was made in opens, so it is seen.
    await waitFor(() => expect(bands()).toContain('3 Glass 1'))
  })

  it('keeps a refused name in its field, with the reason', async () => {
    const taken = { status: 409, body: { error: { code: 'folder_exists', message: 'A folder is there.' } } }
    const { user } = await show({ routes: { [`POST ${F}`]: taken } })
    await user.click(screen.getByRole('button', { name: 'Folder' }))
    await user.type(screen.getByPlaceholderText('Folder name…'), 'Food{Enter}')
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(screen.getByPlaceholderText('Folder name…')).toHaveValue('Food')
  })

  it('asks before deleting, and says what moves where — also while a search hides some of it', async () => {
    const { user, ask, posted } = await show({ query: 'glass' })
    await user.click(within(band('Bottles')).getByRole('button', { name: 'Delete folder' }))
    const question = ask.mock.calls[0][0]
    expect(question.message).toContain(
      'The subfolder and the model in it are kept and moved up into “Packaging”.'
    )
    expect(posted('/delete')).toEqual([])
    act(() => question.onConfirm?.())
    expect(posted('/delete')).toEqual([{ id: 'bottles' }])
  })
})

describe('dragging', () => {
  it('files a model in the innermost folder under the pointer, and only there', async () => {
    const { user, posted } = await show()
    await user.click(band('Packaging'))
    dragTo(card('Carton'), band('Bottles'))
    dragTo(card('Carton'), band('Packaging')) // where it is already
    dragTo(card('Carton'), band('Unsorted'))
    expect(posted('/assign')).toEqual([
      { database: 'Carton', folder_id: 'bottles' },
      { database: 'Carton', folder_id: null }
    ])
  })

  it('moves a folder into another, and out to the top at the foot of the list', async () => {
    const { user, posted } = await show()
    await user.click(band('Packaging'))
    dragTo(band('Bottles'), band('Food'))
    fireEvent.dragStart(band('Bottles'), { dataTransfer })
    const foot = screen.getByRole('button', { name: 'Drop here: top level' })
    fireEvent.dragOver(foot, { dataTransfer })
    fireEvent.drop(foot, { dataTransfer })
    expect(posted('/move')).toEqual([
      { id: 'bottles', parent: 'food' },
      { id: 'bottles', parent: null }
    ])
    expect(posted('/assign')).toEqual([])
  })

  it('says why a folder was not taken, under the folder it was dropped on', async () => {
    const refusal = {
      status: 409,
      body: { error: { code: 'folder_into_itself', message: "'Packaging' cannot be moved into itself." } }
    }
    await show({ routes: { [`POST ${F}/move`]: refusal } })
    dragTo(band('Packaging'), band('Packaging'))
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('cannot be moved into itself')
    expect(alert.closest('.ov-folder')).toBe(band('Packaging').closest('.ov-folder'))
  })

  it('shows the reason on a folder still on show when the target opened only for the drag', async () => {
    const refusal = { status: 409, body: { error: { code: 'folder_too_deep', message: 'Too deep.' } } }
    await show({ routes: { [`POST ${F}/move`]: refusal } })
    const { SPRING_MS } = await import('./useFolderDrag')
    vi.useFakeTimers()
    fireEvent.dragStart(band('Food'), { dataTransfer })
    fireEvent.dragOver(band('Packaging'), { dataTransfer })
    act(() => void vi.advanceTimersByTime(SPRING_MS))
    fireEvent.dragOver(band('Bottles'), { dataTransfer })
    vi.useRealTimers()
    fireEvent.drop(band('Bottles'), { dataTransfer })
    const alert = await screen.findByRole('alert')
    expect(alert.closest('.ov-folder')).toBe(band('Packaging').closest('.ov-folder'))
  })

  it('opens a shut folder the pointer rests on, beside the one the drag came from', async () => {
    const { user, posted } = await show()
    await user.click(band('Unsorted'))
    vi.useFakeTimers()
    const { SPRING_MS } = await import('./useFolderDrag')
    const from = card('Loose one')
    fireEvent.dragStart(from, { dataTransfer })
    fireEvent.dragOver(band('Packaging'), { dataTransfer })
    act(() => void vi.advanceTimersByTime(SPRING_MS))
    expect(from.isConnected).toBe(true)
    fireEvent.dragOver(band('Bottles'), { dataTransfer })
    fireEvent.drop(band('Bottles'), { dataTransfer })
    expect(posted('/assign')).toEqual([{ database: 'Loose one', folder_id: 'bottles' }])
    expect(bands()).toEqual(['1 Food 0', '1 Packaging 3', '1 Unsorted 1']) // shut again
  })
})
