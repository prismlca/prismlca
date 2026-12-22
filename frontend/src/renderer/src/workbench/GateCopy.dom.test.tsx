// @vitest-environment jsdom
/** Copying background data into an empty workspace: the offer, the progress, and what follows. */
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { ImportStatus } from '../components/ImportProgress'
import { POLL_MS } from '../views/useImportJob'
import { makePrism, type PrismFixture } from '../test/prism'
import NewWorkspaceModal from './NewWorkspaceModal'
import SetupGate from './SetupGate'

const SOURCES = [
  {
    workspace: 'Main',
    databases: [
      { name: 'bafu-2026-v1', label: 'BAFU:2026 v1', activities: 11947, indexed: false },
      { name: 'ecoinvent-3.13-cutoff', label: 'ecoinvent 3.13 cut-off', activities: 27400, indexed: true }
    ],
    max_bytes: 2.06e9
  }
]
const job = (over: Partial<ImportStatus>): ImportStatus => ({
  state: 'running',
  step: 'copying',
  detail: '',
  project: 'portfolio',
  copied_from: 'Main',
  progress: 0.4,
  cancellable: true,
  ...over
})

let fixture: PrismFixture
let status: ImportStatus
const setup = (sources: unknown = SOURCES): void => {
  fixture = makePrism({
    'GET /api/v1/setup/background/sources': sources,
    'GET /api/v1/setup/status': () => status,
    'POST /api/v1/setup/background/copy': () => (status = job({})),
    'POST /api/v1/setup/cancel': () => (status = job({ state: 'cancelled', step: 'cancelled' }))
  })
  ;(window as unknown as { prism: unknown }).prism = fixture.prism
}

const gate = (
  over: Partial<Parameters<typeof SetupGate>[0]> = {}
): { onCopied: ReturnType<typeof vi.fn> } => {
  const onCopied = vi.fn()
  render(
    <SetupGate
      project="portfolio"
      error={null}
      onImport={() => {}}
      copyStarted={null}
      onCopied={onCopied}
      projectPicker={<button>picker</button>}
      {...over}
    />
  )
  return { onCopied }
}

describe('the setup gate', () => {
  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    status = { state: 'idle', step: '', detail: '' }
    setup()
  })
  afterEach(() => vi.useRealTimers())

  it('copies the databases that stay ticked, shows the progress and opens the workspace when done', async () => {
    const { onCopied } = gate()
    fireEvent.click(await screen.findByRole('checkbox', { name: /^BAFU:2026 v1/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Copy background data' }))
    expect(await screen.findByRole('progressbar')).toBeTruthy()
    expect(fixture.calls.find((c) => c.method === 'POST')).toMatchObject({
      path: '/api/v1/setup/background/copy',
      body: { workspace: 'Main', databases: ['ecoinvent-3.13-cutoff'] }
    })
    // Nothing to choose meanwhile, and no other workspace can be opened.
    expect(screen.queryByRole('button', { name: 'Import ecoinvent' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'picker' })).toBeNull()
    expect(onCopied).not.toHaveBeenCalled()
    status = job({ state: 'done', step: 'finished', progress: 1 })
    await act(() => vi.advanceTimersByTimeAsync(POLL_MS))
    expect(onCopied).toHaveBeenCalledTimes(1)
  })

  it('follows the copy the New workspace dialog started, also one that is over already', async () => {
    status = job({ state: 'done', step: 'finished' })
    const { onCopied } = gate({ copyStarted: job({}) })
    await waitFor(() => expect(onCopied).toHaveBeenCalledTimes(1))
  })

  it('follows a copy whose start was not answered, and shows a refusal', async () => {
    fixture.setRoute('POST /api/v1/setup/background/copy', () => ({ status: 500, body: {} }))
    gate()
    fireEvent.click(await screen.findByRole('button', { name: 'Copy background data' }))
    expect(await screen.findByRole('alert')).toBeTruthy()
    fixture.setRoute('POST /api/v1/setup/background/copy', () => {
      status = job({ started_at: Date.now() / 1000 + 1 })
      return { status: 500, body: {} }
    })
    fireEvent.click(screen.getByRole('button', { name: 'Copy background data' }))
    expect(await screen.findByRole('heading', { name: 'Copying background data' })).toBeTruthy()
  })

  it('finds a copy that is running when it opens', async () => {
    status = job({})
    gate()
    expect(await screen.findByRole('heading', { name: 'Copying background data' })).toBeTruthy()
  })

  it('says why a copy ended and offers every way in again', async () => {
    status = job({})
    const { onCopied } = gate()
    fireEvent.click(await screen.findByRole('button', { name: 'Cancel copy' }))
    await act(() => vi.advanceTimersByTimeAsync(POLL_MS))
    expect(screen.getByRole('status').textContent).toContain('cancelled')
    expect(screen.getByRole('button', { name: 'Import ecoinvent' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Copy background data' })).toBeTruthy()
    expect(onCopied).not.toHaveBeenCalled()
  })

  it('leaves an import and a copy into another workspace alone', async () => {
    status = job({ copied_from: null })
    gate()
    await screen.findByRole('button', { name: 'Copy background data' })
    expect(screen.queryByRole('progressbar')).toBeNull()
  })

  it.each([
    ['no other workspace has background data', [], 'portfolio'],
    ["Brightway's own workspace is open", SOURCES, 'default']
  ])('offers no copy when %s', async (_why, sources, project) => {
    setup(sources)
    gate({ project })
    await act(() => vi.advanceTimersByTimeAsync(50))
    expect(screen.queryByRole('button', { name: 'Copy background data' })).toBeNull()
    expect(screen.getByRole('button', { name: 'Import BAFU' })).toBeTruthy()
  })
})

describe('the New workspace dialog', () => {
  const dialog = (): ReturnType<typeof vi.fn> => {
    const onCreate = vi.fn(async () => {})
    render(<NewWorkspaceModal onClose={() => {}} onCreate={onCreate} />)
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'portfolio' } })
    return onCreate
  }
  const create = (): HTMLButtonElement => screen.getByRole('button', { name: 'Create' })

  it('creates an empty workspace unless a source is chosen', async () => {
    setup()
    const onCreate = dialog()
    await screen.findByRole('combobox', { name: 'Background data' })
    await act(async () => void fireEvent.click(create()))
    expect(onCreate).toHaveBeenCalledWith('portfolio', null)
  })

  it('hands on the workspace and the ticked databases, and wants at least one', async () => {
    setup()
    const onCreate = dialog()
    fireEvent.change(await screen.findByRole('combobox', { name: 'Background data' }), {
      target: { value: 'Main' }
    })
    const [bafu, ecoinvent] = screen.getAllByRole('checkbox')
    fireEvent.click(ecoinvent)
    fireEvent.click(bafu)
    expect(create().disabled).toBe(true)
    fireEvent.click(ecoinvent)
    await act(async () => void fireEvent.click(create()))
    expect(onCreate).toHaveBeenCalledWith('portfolio', {
      workspace: 'Main',
      databases: ['ecoinvent-3.13-cutoff']
    })
  })

  it('asks for the name only when there is nothing to copy', async () => {
    setup([])
    dialog()
    await act(async () => {})
    expect(screen.queryByRole('combobox')).toBeNull()
    expect(create().disabled).toBe(false)
  })
})
