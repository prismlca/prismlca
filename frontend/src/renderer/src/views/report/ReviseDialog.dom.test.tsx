import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import ReviseDialog from './ReviseDialog'
import type { ReportSection } from '../../lib/report/model'

const api = vi.hoisted(() => vi.fn())
vi.mock('../../lib/api', () => ({ api }))
const ai = vi.hoisted(() => ({
  aiReviseEstimate: vi.fn(),
  aiWriteSection: vi.fn(),
  aiCancel: vi.fn(async () => ({ ok: true })),
  onAiWritePhase: vi.fn(() => () => {})
}))
vi.mock('../../lib/ai', () => ai)

/**
 * "Revise…": the request, the estimate before the run, the changed sentences after it — and nothing
 * stored until the author says so.
 */
const BASE = '/api/v1/report/one/db/rep-1'
const TEXT = 'Packaging leads at {{hotspots.0.share_text}}. It is, beyond all doubt, the decisive phase.'
const REVISED = 'Packaging leads at {{hotspots.0.share_text}}. It is the decisive phase.'
const section = {
  id: 's1',
  kind: 'prose',
  title: 'Interpretation',
  text: TEXT,
  extra_instructions: 'Keep it short.'
} as unknown as ReportSection

let brief: Record<string, unknown>
let stored: Array<Record<string, unknown>>

function backend(method: string, path: string, body?: Record<string, unknown>): Promise<unknown> {
  if (path.endsWith('/update-brief')) return Promise.resolve(structuredClone(brief))
  if (path.endsWith('/proposal')) {
    if (body?.store) stored.push(body)
    return Promise.resolve(
      body?.store ? { stored: true, findings: [] } : { ok: true, storable: true, findings: [] }
    )
  }
  if (path.endsWith('/resolved'))
    return Promise.resolve({
      texts: (body?.texts as string[]).map((t) => t.replace('{{hotspots.0.share_text}}', '60 %'))
    })
  return Promise.reject(new Error(`unexpected ${method} ${path}`))
}

function open() {
  const onStored = vi.fn()
  const onClose = vi.fn()
  render(<ReviseDialog base={BASE} database="db" section={section} onStored={onStored} onClose={onClose} />)
  return { onStored, onClose }
}

const ask = (request: string): void => {
  fireEvent.change(screen.getByRole('textbox', { name: 'What should change' }), {
    target: { value: request }
  })
  fireEvent.click(screen.getByRole('button', { name: 'Revise' }))
}

beforeEach(() => {
  api.mockReset()
  api.mockImplementation(backend)
  stored = []
  brief = { update: { text: TEXT, printed: TEXT }, snapshot_id: 'snap', text_version: 'tv-1' }
  ai.aiReviseEstimate.mockResolvedValue({
    writer: 'Writer Model',
    reader: 'Reader Model',
    cost: { low: 0.012, typical: 0.031 },
    unpriced: [],
    ceiling: 15
  })
  ai.aiWriteSection.mockReset()
  ai.aiWriteSection.mockResolvedValue({
    text: REVISED,
    model: 'writer-m',
    lookups: [],
    findings: [],
    attempts: 1,
    figure: null,
    review: { reviewer: 'reader-m', rounds: 1, issues: [], questions: [], hints: {} },
    claimsUnchanged: true
  })
})

describe('revising a chapter', () => {
  it('says what it will cost and which instructions still bound it before anything runs', async () => {
    open()
    expect(
      await screen.findByText(/Estimated cost: about \$0.01 to \$0.03 — Writer Model writes/)
    ).toBeTruthy()
    expect(screen.getByText(/additional instructions still apply: “Keep it short.”/)).toBeTruthy()
    expect(ai.aiWriteSection).not.toHaveBeenCalled()
    expect((screen.getByRole('button', { name: 'Revise' }) as HTMLButtonElement).disabled).toBe(true)
  })

  it('shows the changed sentences as printed, and stores only on the author’s word', async () => {
    const { onStored, onClose } = open()
    ask('Take the hedging out of the second sentence.')
    expect(await screen.findByText('Store revision')).toBeTruthy()
    const [sent] = ai.aiWriteSection.mock.calls[0] as [
      { update: { request: string } },
      string,
      string,
      string
    ]
    expect(sent.update.request).toBe('Take the hedging out of the second sentence.')
    // Checked once more without storing, as a revision, with what the writer said about its claims.
    expect(api).toHaveBeenCalledWith(
      'POST',
      `${BASE}/sections/s1/proposal`,
      expect.objectContaining({ store: false, revise: true, claims_unchanged: true, reviewed_by: 'reader-m' })
    )
    expect(api).toHaveBeenCalledWith(
      'POST',
      `${BASE}/sections/s1/resolved`,
      expect.objectContaining({ pins: false })
    )
    // Only the changed sentence, word against word; the untouched one with its figure is not shown.
    expect(document.querySelector('.rsec-revise-pair del')?.textContent).toContain('beyond all doubt,')
    expect(screen.queryByText(/Packaging leads/)).toBeNull()
    expect(screen.getByText(/Read by reader-m: nothing to object to/)).toBeTruthy()
    expect(stored).toHaveLength(0)

    fireEvent.click(screen.getByRole('button', { name: 'Store revision' }))
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    expect(stored[0]).toMatchObject({
      text: REVISED,
      store: true,
      revise: true,
      expected_text_version: 'tv-1'
    })
    expect(onStored).toHaveBeenCalled()
  })

  it('says why the writer declined, and stores nothing', async () => {
    ai.aiWriteSection.mockResolvedValue({
      text: TEXT,
      model: 'writer-m',
      lookups: [],
      findings: [{ kind: 'revise_declined', detail: 'No 2030 figure in the data.' }],
      attempts: 2,
      figure: null,
      incomplete: true,
      declined: 'No 2030 figure in the data.'
    })
    open()
    ask('Add the 2030 target.')
    expect(
      await screen.findByText(
        /The writer did not make this change: No 2030 figure in the data. Nothing was stored./
      )
    ).toBeTruthy()
    expect(api.mock.calls.filter(([, path]) => String(path).endsWith('/proposal'))).toHaveLength(0)
  })

  it('says why the check refused the result, and stores nothing', async () => {
    api.mockImplementation((method: string, path: string, body?: Record<string, unknown>) =>
      path.endsWith('/proposal')
        ? Promise.resolve({
            ok: false,
            storable: false,
            findings: [{ kind: 'unknown_reference', detail: 'ref:t-x' }]
          })
        : backend(method, path, body)
    )
    open()
    ask('Point at the table.')
    expect(await screen.findByText(/could not be stored: The text refers to a table or figure/)).toBeTruthy()
    expect(stored).toHaveLength(0)
  })

  it('starts no paid call when Stop comes while the brief is still being built', async () => {
    let briefs = 0
    let release: () => void = () => {}
    api.mockImplementation((method: string, path: string, body?: Record<string, unknown>) =>
      // The estimate's brief answers; the run's waits until the author has pressed Stop.
      path.endsWith('/update-brief') && ++briefs > 1
        ? new Promise((r) => (release = () => r(structuredClone(brief))))
        : backend(method, path, body)
    )
    open()
    await screen.findByText(/Estimated cost/)
    ask('Shorten it.')
    fireEvent.click(await screen.findByRole('button', { name: 'Stop' }))
    release()
    expect(await screen.findByText('Canceled — nothing was stored.')).toBeTruthy()
    await new Promise((r) => setTimeout(r, 0))
    expect(ai.aiWriteSection).not.toHaveBeenCalled()
  })

  it('waits for a stopped writer to let go of the chapter before it offers Revise again', async () => {
    let finish: (v: unknown) => void = () => {}
    ai.aiWriteSection.mockImplementation(() => new Promise((r) => (finish = r)))
    open()
    await screen.findByText(/Estimated cost/)
    ask('Shorten it.')
    await waitFor(() => expect(ai.aiWriteSection).toHaveBeenCalled())
    fireEvent.click(screen.getByRole('button', { name: 'Stop' }))
    expect(await screen.findByText('Canceled — nothing was stored.')).toBeTruthy()
    const stopping = screen.getByRole('button', { name: /Stopping/ }) as HTMLButtonElement
    expect(stopping.disabled).toBe(true)
    finish({ text: TEXT, model: 'w', lookups: [], findings: [], attempts: 1, figure: null, incomplete: true })
    const again = (await screen.findByRole('button', { name: 'Revise' })) as HTMLButtonElement
    expect(again.disabled).toBe(false)
    // Nothing of the stopped run is shown or stored.
    expect(screen.queryByText(/Store revision/)).toBeNull()
  })

  it('pays for nothing when the chapter turned out to need an update', async () => {
    brief = { ...brief, update: { text: TEXT, printed: TEXT, needs_update: true } }
    open()
    ask('Shorten it.')
    expect(await screen.findByText(/update it first/)).toBeTruthy()
    expect(ai.aiWriteSection).not.toHaveBeenCalled()
  })
})
