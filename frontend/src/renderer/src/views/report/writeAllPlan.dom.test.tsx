import { describe, expect, it, vi } from 'vitest'
import { act, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import useChapterWriter from './useChapterWriter'
import type { StoredReportFull } from '../../lib/report/model'
import { renderWithPrism } from '../../test/render'

const BASE = '/api/v1/report/one/db/rep-1'

/**
 * "Write all" on a report with nothing written must open its plan without calculating anything: there is
 * no text to check, and whether review findings need translating is a question for the review log. The
 * full translations endpoint builds the analysis snapshot — every indicator of every variant — and once
 * held this dialog in "checking" for minutes on an empty report.
 */
describe('the Write all plan on an empty report', () => {
  function Host(props: Parameters<typeof useChapterWriter>[0]): JSX.Element {
    const writer = useChapterWriter(props)
    return (
      <>
        <button onClick={() => void writer.planAll()}>plan</button>
        <output>{writer.plan ? (writer.plan.checking ? 'checking' : 'ready') : 'closed'}</output>
      </>
    )
  }

  it('asks the review log, not the snapshot', async () => {
    const user = userEvent.setup()
    const empty = {
      id: 'rep-1',
      lang: 'en',
      sections: [
        { id: 's1', kind: 'goal_scope', title: '', text: '' },
        { id: 's2', kind: 'lcia', title: '', text: '' }
      ]
    } as unknown as StoredReportFull
    const loadStaleness = vi.fn(async () => ({}))
    const { prism } = renderWithPrism(
      <Host
        base={BASE}
        database="db"
        reportLang="en"
        studyLang="en"
        studyLangGuessed={false}
        reportRef={{ current: empty }}
        stale={{}}
        blocker={() => null}
        load={async () => {}}
        loadStaleness={loadStaleness}
        setStale={vi.fn()}
        setStaleFailure={vi.fn()}
        setError={vi.fn()}
        openChapter={vi.fn()}
      />,
      { routes: { [`POST ${BASE}/translations/foreign`]: { foreign: [] } } }
    )

    await user.click(screen.getByRole('button', { name: 'plan' }))
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('ready'))
    expect(prism.calls.some((c) => c.path === `${BASE}/translations/foreign`)).toBe(true)
    // The full translations list builds the snapshot; the light one answers from the review log.
    expect(prism.calls.some((c) => c.path === `${BASE}/translations`)).toBe(false)
    // With nothing written the hook checks no chapter itself; it asks the page's own check, which the
    // backend answers without computing when no chapter holds text.
    expect(prism.calls.some((c) => c.path === `${BASE}/staleness`)).toBe(false)
    expect(loadStaleness).toHaveBeenCalledTimes(1)
  })
})

/**
 * The dialog draws from the last known state and re-sorts itself when the check lands. A box nobody
 * clicked follows the finished check; and a check the author walked away from — cancelled, the dialog
 * opened again — must not land on the dialog that replaced it.
 */
describe('the Write all plan when the check lands', () => {
  const report = {
    id: 'rep-1',
    lang: 'en',
    sections: [
      { id: 's1', kind: 'lcia', title: '', text: 'Written.', order: 1 },
      { id: 's2', kind: 'goal_scope', title: '', text: 'Written.', order: 2 }
    ]
  } as unknown as StoredReportFull
  const upToDate = (id: string): unknown => ({ section_id: id, remedy: 'none', findings: [], rebindable: 0 })
  const outOfDate = (id: string): unknown => ({
    section_id: id,
    remedy: 'review',
    findings: [{ kind: 'ranks', severity: 'review', message: 'a rank changed' }],
    rebindable: 0
  })
  // What the panel knew when the dialog opened: both chapters up to date, so both read "Keep".
  const known = { s1: upToDate('s1'), s2: upToDate('s2') } as never

  function Host(props: Parameters<typeof useChapterWriter>[0]): JSX.Element {
    const writer = useChapterWriter(props)
    const plan = writer.plan
    return (
      <>
        <button onClick={() => void writer.planAll()}>plan</button>
        <button onClick={() => writer.setPlan(null)}>cancel</button>
        <output>
          {plan
            ? `${plan.checking ? 'checking' : 'ready'} ` +
              plan.items
                .map(
                  (i) => `${i.section.id}:${i.action}:${plan.chosen.includes(i.section.id) ? 'on' : 'off'}`
                )
                .join(' ')
            : 'closed'}
        </output>
      </>
    )
  }

  function renderHost(staleness: (body: unknown) => unknown): void {
    renderWithPrism(
      <Host
        base={BASE}
        database="db"
        reportLang="en"
        studyLang="en"
        studyLangGuessed={false}
        reportRef={{ current: report }}
        stale={known}
        blocker={() => null}
        load={async () => {}}
        loadStaleness={vi.fn(async () => ({}))}
        setStale={vi.fn()}
        setStaleFailure={vi.fn()}
        setError={vi.fn()}
        openChapter={vi.fn()}
      />,
      {
        routes: {
          [`POST ${BASE}/staleness`]: staleness,
          [`POST ${BASE}/translations/foreign`]: { foreign: [] }
        }
      }
    )
  }

  it('ticks a chapter that turned from Keep to Update while nobody touched its box', async () => {
    const user = userEvent.setup()
    renderHost((body) => {
      const id = (body as { section_ids: string[] }).section_ids[0]
      return { chapters: [id === 's1' ? outOfDate(id) : upToDate(id)] }
    })
    await user.click(screen.getByRole('button', { name: 'plan' }))
    await waitFor(() =>
      expect(screen.getByRole('status')).toHaveTextContent('ready s1:update:on s2:keep:off')
    )
  })

  it('keeps an abandoned check off the dialog that replaced it', async () => {
    const user = userEvent.setup()
    // The first check hangs on its first chapter until the test lets it fail; every later one answers
    // at once, with s1 out of date.
    let failFirst: (() => void) | null = null
    renderHost((body) => {
      const id = (body as { section_ids: string[] }).section_ids[0]
      if (!failFirst)
        return new Promise((resolve) => {
          failFirst = () => resolve({ status: 500, body: { detail: 'the old check failed' } })
        })
      return { chapters: [id === 's1' ? outOfDate(id) : upToDate(id)] }
    })
    await user.click(screen.getByRole('button', { name: 'plan' }))
    await waitFor(() => expect(failFirst).not.toBeNull())
    await user.click(screen.getByRole('button', { name: 'cancel' }))
    await user.click(screen.getByRole('button', { name: 'plan' }))
    await waitFor(() =>
      expect(screen.getByRole('status')).toHaveTextContent('ready s1:update:on s2:keep:off')
    )

    // The old check fails only now. Had it landed, its fallback plan ("not compared") would have
    // turned s1 back into an unticked "Keep".
    await act(async () => {
      failFirst?.()
      await new Promise((resolve) => setTimeout(resolve, 20))
    })
    expect(screen.getByRole('status')).toHaveTextContent('ready s1:update:on s2:keep:off')
  })

  it('keeps Run shut until its own check lands, when an abandoned one lands first', async () => {
    const user = userEvent.setup()
    // Every chapter's check waits until the test answers it, in the order the hook asked.
    const pending: Array<() => void> = []
    renderHost((body) => {
      const id = (body as { section_ids: string[] }).section_ids[0]
      return new Promise((resolve) => {
        pending.push(() => resolve({ chapters: [id === 's1' ? outOfDate(id) : upToDate(id)] }))
      })
    })
    await user.click(screen.getByRole('button', { name: 'plan' }))
    await waitFor(() => expect(pending).toHaveLength(1))
    await user.click(screen.getByRole('button', { name: 'cancel' }))
    await user.click(screen.getByRole('button', { name: 'plan' }))
    await waitFor(() => expect(pending).toHaveLength(2))

    // The abandoned check answers first: the open dialog is not its to settle.
    await act(async () => {
      pending[0]()
      await new Promise((resolve) => setTimeout(resolve, 20))
    })
    expect(pending).toHaveLength(2) // and it asked about no further chapter
    expect(screen.getByRole('status')).toHaveTextContent('checking s1:keep:off s2:keep:off')

    // Its own check lands.
    pending[1]()
    await waitFor(() => expect(pending).toHaveLength(3))
    pending[2]()
    await waitFor(() =>
      expect(screen.getByRole('status')).toHaveTextContent('ready s1:update:on s2:keep:off')
    )
  })
})
