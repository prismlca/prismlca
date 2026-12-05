import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { renderWithPrism } from '../../test/render'
import type { DatabaseInfo } from '../../lib/api'
import FolderModels from './FolderModels'
import type { ModelCardActions } from './ModelCard'

/** An IntersectionObserver the test steers: `near()` tells the newest observer its sentinel came into view. */
const io = vi.hoisted(() => ({ callbacks: [] as ((e: { isIntersecting: boolean }[]) => void)[] }))
class FakeObserver {
  constructor(private cb: (e: { isIntersecting: boolean }[]) => void) {}
  observe(): void {
    io.callbacks.push(this.cb)
  }
  unobserve(): void {}
  disconnect(): void {
    io.callbacks = io.callbacks.filter((c) => c !== this.cb)
  }
  takeRecords(): [] {
    return []
  }
}
const near = (): void => act(() => io.callbacks.at(-1)?.([{ isIntersecting: true }]))

beforeEach(() => {
  io.callbacks = []
  vi.stubGlobal('IntersectionObserver', FakeObserver)
})
afterEach(() => vi.unstubAllGlobals())

const fg = (name: string): DatabaseInfo => ({ name, node_count: 1, read_only: false, kind: 'foreground' })
const actions = (): ModelCardActions => ({
  onOpen: vi.fn(),
  onInfo: vi.fn(),
  onDuplicate: vi.fn(),
  onExport: vi.fn(),
  onDelete: vi.fn(),
  onDragStart: vi.fn(),
  onDragEnd: vi.fn()
})
const cards = (): number => document.querySelectorAll('.ov-model').length

describe('a folder with many models', () => {
  it('lays out the first cards and adds the next ones as its end comes near', () => {
    const many = Array.from({ length: 150 }, (_, i) => fg(`model ${i}`))
    const a = actions()
    const view = render(<FolderModels models={many} snippets={{}} dragging={null} query="" actions={a} />)
    expect(cards()).toBe(60)
    near()
    expect(cards()).toBe(120)
    near()
    expect(cards()).toBe(150)
    expect(document.querySelector('.ov-folder-more')).toBeNull() // nothing left to wait for

    view.rerender(<FolderModels models={many} snippets={{}} dragging={null} query="mod" actions={a} />)
    expect(cards()).toBe(60) // a new search starts at the top
  })

  it('watches the end of a folder that grows past one step, and of a search widened again', () => {
    const a = actions()
    const sixty = Array.from({ length: 60 }, (_, i) => fg(`model ${i}`))
    const view = render(<FolderModels models={sixty} snippets={{}} dragging={null} query="" actions={a} />)
    expect(document.querySelector('.ov-folder-more')).toBeNull() // all shown, nothing to watch yet

    const grown = [...sixty, fg('model 60'), fg('model 61')]
    view.rerender(<FolderModels models={grown} snippets={{}} dragging={null} query="" actions={a} />)
    expect(cards()).toBe(60)
    near() // the end that appeared only now is watched
    expect(cards()).toBe(62)

    view.rerender(
      <FolderModels models={grown.slice(0, 3)} snippets={{}} dragging={null} query="model 6" actions={a} />
    )
    expect(document.querySelector('.ov-folder-more')).toBeNull()
    view.rerender(<FolderModels models={grown} snippets={{}} dragging={null} query="" actions={a} />)
    expect(cards()).toBe(60)
    near()
    expect(cards()).toBe(62)
  })

  it('shows each model with its goal and scope and gives its name to every action', async () => {
    const a = actions()
    render(
      <FolderModels
        models={[fg('PET bottle')]}
        snippets={{ 'PET bottle': 'Carbon footprint — cradle to gate' }}
        dragging={null}
        query=""
        actions={a}
      />
    )
    expect(screen.getByText('Carbon footprint — cradle to gate')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Duplicate model' }))
    expect(a.onDuplicate).toHaveBeenCalledWith('PET bottle')
    expect(a.onOpen).not.toHaveBeenCalled() // an action button does not also open the model
    await userEvent.click(screen.getByText('PET bottle'))
    expect(a.onOpen).toHaveBeenCalledWith('PET bottle')
  })
})

describe('the overview', () => {
  const props = {
    project: 'p',
    methodsCount: 0,
    onOpenModel: () => {},
    onImportedModel: () => {},
    onImportedDatabase: () => {},
    onRenamedModel: () => {},
    onModelInfoClosed: () => {},
    onNewModel: () => {},
    onDuplicateModel: () => {},
    onDeleteModel: () => {},
    onCheckUpdates: () => {}
  }

  it("reads every model's goal and scope in one request", async () => {
    const { default: Overview } = await import('../Overview')
    const models = [fg('PET bottle'), fg('Glass jar'), fg('Steel can')]
    const view = renderWithPrism(<Overview {...props} databases={models} />, {
      routes: {
        'GET /api/v1/databases/folders': { folders: [], of: {} },
        'GET /api/v1/study/snippets': {
          models: { 'PET bottle': { goal: 'Carbon footprint', scope: 'cradle to gate' } }
        }
      }
    })
    await userEvent.type(screen.getByPlaceholderText('Find a model…'), 'PET') // a search opens the folders
    expect(await screen.findByText('Carbon footprint — cradle to gate')).toBeInTheDocument()
    const study = view.prism.calls.filter((c) => c.path.startsWith('/api/v1/study'))
    expect(study.map((c) => `${c.method} ${c.path}`)).toEqual(['GET /api/v1/study/snippets'])
  })
})
