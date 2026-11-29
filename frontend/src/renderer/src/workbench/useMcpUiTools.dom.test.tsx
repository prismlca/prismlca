import { describe, expect, it, vi } from 'vitest'
import { renderHook, waitFor } from '@testing-library/react'
import { makePrism } from '../test/prism'
import { useMcpUiTools, type McpUiToolsDeps } from './useMcpUiTools'
import { pendingReportJump, requestReportJump } from '../views/report/reportJump'

/**
 * `canvas_view open_model` as an external agent reaches it. The React copy of the database list is
 * refreshed after every mutation without being waited for, so a model `manage_model create` made
 * one call earlier is not in it yet — the open used to answer "No model … in this workspace" four
 * times out of four with an MCP client.
 */
function setup(databases: McpUiToolsDeps['databases'], fresh: McpUiToolsDeps['databases']) {
  const results: Array<{ ok: boolean; result: unknown }> = []
  const fixture = makePrism(
    {},
    { ai: { uiResult: (_id: string, ok: boolean, result: unknown) => results.push({ ok, result }) } }
  )
  ;(window as unknown as { prism: unknown }).prism = fixture.prism
  const openModel = vi.fn()
  const refreshDatabases = vi.fn(async () => fresh)
  renderHook(() =>
    useMcpUiTools({
      activeDb: 'old',
      databases,
      view: 'overview',
      setView: () => {},
      openModel,
      refreshDatabases,
      selected: [],
      resultsTab: 'overview'
    })
  )
  const open = (name: string): void =>
    fixture.emitUiTool({ reqId: 'r1', name: 'open_model', args: { database: name }, sessionId: 's1' })
  return { results, openModel, refreshDatabases, open }
}

const OLD = { name: 'old', kind: 'foreground' }
const NEW = { name: 'QA MCP sofort 1', kind: 'foreground' }

describe('open_model from an external agent', () => {
  it('opens a model the React list has not caught up with yet', async () => {
    const t = setup([OLD], [OLD, NEW])
    t.open(NEW.name)
    await waitFor(() => expect(t.results).toHaveLength(1))
    expect(t.results[0].result).toEqual({ ok: true, active_model: NEW.name, view: 'model' })
    expect(t.openModel).toHaveBeenCalledWith(NEW.name)
  })

  it('does not ask the backend for a model the list already holds', async () => {
    const t = setup([OLD, NEW], [OLD, NEW])
    t.open(NEW.name)
    await waitFor(() => expect(t.results).toHaveLength(1))
    expect(t.refreshDatabases).not.toHaveBeenCalled()
  })

  it('still refuses a name that does not exist, and a background', async () => {
    const t = setup([OLD], [OLD, { name: 'ecoinvent', kind: 'background' }])
    t.open('nope')
    await waitFor(() => expect(t.results).toHaveLength(1))
    expect(t.results[0].result).toEqual({ error: 'No model "nope" in this workspace.' })
    t.open('ecoinvent')
    await waitFor(() => expect(t.results).toHaveLength(2))
    expect(t.results[1].result).toEqual({ error: '"ecoinvent" is a background database, not a model.' })
  })
})

describe('open_page at a report chapter', () => {
  function setupPage() {
    const results: Array<{ ok: boolean; result: unknown }> = []
    const fixture = makePrism(
      {},
      { ai: { uiResult: (_id: string, ok: boolean, result: unknown) => results.push({ ok, result }) } }
    )
    ;(window as unknown as { prism: unknown }).prism = fixture.prism
    const setView = vi.fn()
    renderHook(() =>
      useMcpUiTools({
        activeDb: 'Shampoo',
        databases: [],
        view: 'model',
        setView,
        openModel: () => {},
        refreshDatabases: async () => [],
        selected: [],
        resultsTab: 'overview'
      })
    )
    const open = (args: Record<string, unknown>): void =>
      fixture.emitUiTool({ reqId: 'r1', name: 'open_page', args, sessionId: 's1' })
    return { results, setView, open }
  }

  it('hands the report and the chapter to the Report page and switches to it', async () => {
    requestReportJump({ database: '∅', report: '∅' })
    const t = setupPage()
    t.open({ page: 'report', database: 'Shampoo', report: 'rep-1', chapter: 'sec-a' })
    await waitFor(() => expect(t.results).toHaveLength(1))
    expect(t.results[0].result).toEqual({ ok: true, view: 'report' })
    expect(t.setView).toHaveBeenCalledWith('report')
    expect(pendingReportJump()).toEqual({ database: 'Shampoo', report: 'rep-1', chapter: 'sec-a' })
  })

  it('refuses a report of a model the window does not show, and stays where it is', async () => {
    requestReportJump({ database: '∅', report: '∅' })
    const t = setupPage()
    t.open({ page: 'report', database: 'Other', report: 'rep-9', chapter: 'sec-a' })
    await waitFor(() => expect(t.results).toHaveLength(1))
    expect((t.results[0].result as { error: string }).error).toMatch(
      /window shows the model "Shampoo".*belongs to "Other".*open_model/
    )
    expect(t.setView).not.toHaveBeenCalled()
    expect(pendingReportJump()).toEqual({ database: '∅', report: '∅' })
  })

  it('opens a plain page as before', async () => {
    const t = setupPage()
    t.open({ page: 'results' })
    await waitFor(() => expect(t.results).toHaveLength(1))
    expect(t.setView).toHaveBeenCalledWith('results')
  })
})
