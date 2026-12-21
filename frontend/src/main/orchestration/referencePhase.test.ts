/**
 * The research phase before the pilots: which families it researches, how many at a time, and how it keeps to the
 * run's budget. The research itself (referenceResearch.ts) and the backend's plan are stood in for.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { Transport } from './coreCalls'
import { BudgetBook } from './costs'
import type { RunRecord } from './runRecords'

const settings: { webSearchEnabled?: boolean } = {}
vi.mock('../settings', () => ({ getSettings: () => settings }))

const plan = vi.fn()
vi.mock('./referenceRecords', () => ({ references: { plan: (...a: unknown[]) => plan(...a) } }))

type Opts = { family: string; onBooked: (cost: number, spentNow: number | null) => void }
const research = vi.fn()
vi.mock('./referenceResearch', () => ({ researchFamily: (o: Opts) => research(o) }))

const { researchPhase, pilotFamilies } = await import('./referencePhase')

const task = (family: string, state = 'queued', role = 'pilot') => ({ family, state, role })
const run = (over: Partial<RunRecord> = {}): RunRecord =>
  ({
    id: 'run-1',
    portfolio_id: 'pf-1',
    phase: 'pilots',
    research: { on: true, model: 'anthropic/claude-sonnet-5-5' },
    tasks: [
      task('Shampoo'),
      task('Shampoo'),
      task('Dishwash', 'interrupted'),
      task('Toothpaste', 'finished'),
      task('Soap', 'queued', 'follower'),
      task('Serum')
    ],
    ...over
  }) as unknown as RunRecord

function env(book: BudgetBook, over: Partial<Parameters<typeof researchPhase>[0]> = {}) {
  const seen: string[][] = []
  return {
    seen,
    e: {
      api: {} as Transport,
      run: run(),
      book,
      signal: new AbortController().signal,
      taking: () => true,
      monthly: () => undefined,
      over: vi.fn(),
      onChange: (now: string[]) => seen.push(now),
      ...over
    }
  }
}

beforeEach(() => {
  settings.webSearchEnabled = true
  plan.mockReset()
  research.mockReset()
  plan.mockImplementation(async (_api: unknown, _pid: string, families: string[]) => ({
    families: families.map((family) => ({ family, why: family === 'Serum' ? 'A range fits already.' : '' })),
    research_cap_usd: 1.5
  }))
})

describe('the research phase', () => {
  it('researches the families of the pilots still to be built, unless a range fits already, two at a time', async () => {
    expect(pilotFamilies(run())).toEqual(['Shampoo', 'Dishwash', 'Serum'])
    let inFlight = 0
    let most = 0
    research.mockImplementation(async (o: Opts) => {
      inFlight++
      most = Math.max(most, inFlight)
      await new Promise((r) => setTimeout(r, 5))
      o.onBooked(0.3, null)
      inFlight--
      return { family: o.family, outcome: 'found', counted: 2, costUsd: 0.3, note: '' }
    })
    const book = new BudgetBook(0, 0, 0.1)
    const { e, seen } = env(book)
    const done = await researchPhase(e)
    expect(plan).toHaveBeenCalledWith(e.api, 'pf-1', ['Shampoo', 'Dishwash', 'Serum'])
    expect(done.map((d) => d.family).sort()).toEqual(['Dishwash', 'Shampoo'])
    expect(most).toBe(2)
    expect(seen.at(-1)).toEqual([])
    expect(book.spent).toBeCloseTo(0.6)
    expect(book.heldBack()).toBe(0)
  })

  it('does nothing when the profile does not ask for it, or web search is off', async () => {
    const book = new BudgetBook(0, 0, 0.1)
    expect(await researchPhase(env(book, { run: run({ research: { on: false, model: '' } }) }).e)).toEqual([])
    settings.webSearchEnabled = false
    expect(await researchPhase(env(book).e)).toEqual([])
    expect(plan).not.toHaveBeenCalled()
  })

  it('researches one at a time when the budget holds only one, and stops the run once it is spent', async () => {
    let inFlight = 0
    let most = 0
    research.mockImplementation(async (o: Opts) => {
      inFlight++
      most = Math.max(most, inFlight)
      await new Promise((r) => setTimeout(r, 5))
      o.onBooked(o.family === 'Dishwash' ? 2 : 0.02, null)
      inFlight--
      return { family: o.family, outcome: 'found', counted: 2, costUsd: 0, note: '' }
    })
    // 1.5 cap + 0.1 surcharge per research: a budget of 2 holds one at a time.
    const book = new BudgetBook(2, 0, 0.1)
    const { e } = env(book)
    const done = await researchPhase(e)
    expect(most).toBe(1)
    expect(done.map((d) => d.family)).toEqual(['Shampoo', 'Dishwash'])
    expect(e.over).toHaveBeenCalledTimes(1)
  })

  it('leaves the rest without once the budget cannot hold another research', async () => {
    research.mockImplementation(async (o: Opts) => {
      o.onBooked(0.6, null)
      return { family: o.family, outcome: 'found', counted: 2, costUsd: 0.6, note: '' }
    })
    const book = new BudgetBook(2, 0, 0.1)
    const done = await researchPhase(env(book).e)
    expect(done.map((d) => d.family)).toEqual(['Shampoo'])
    expect(book.spent).toBeCloseTo(0.6)
  })

  it('says why a family could not be researched and releases what it held', async () => {
    research.mockImplementation(async (o: Opts) => {
      if (o.family === 'Dishwash') throw new Error('Research refused: a batch run holds the workspace.')
      return { family: o.family, outcome: 'none', counted: 0, costUsd: 0, note: 'No comparable study.' }
    })
    const book = new BudgetBook(10, 0, 0.1)
    const done = await researchPhase(env(book).e)
    expect(done.find((d) => d.family === 'Dishwash')).toMatchObject({
      outcome: 'failed',
      note: 'Research refused: a batch run holds the workspace.'
    })
    expect(book.heldBack()).toBe(0)
  })

  it('starts nothing new once the run stops taking work', async () => {
    let taking = true
    research.mockImplementation(async (o: Opts) => {
      // Paused while the first research runs: it ends, no other starts.
      taking = false
      return { family: o.family, outcome: 'found', counted: 2, costUsd: 0, note: '' }
    })
    const done = await researchPhase(env(new BudgetBook(0, 0, 0.1), { taking: () => taking }).e)
    expect(done.map((d) => d.family)).toEqual(['Shampoo'])
    expect(research).toHaveBeenCalledTimes(1)
  })

  it('starts nothing new once web search is switched off in Settings', async () => {
    research.mockImplementation(async (o: Opts) => {
      // Switched off while the first research runs: it ends, no other starts.
      settings.webSearchEnabled = false
      return { family: o.family, outcome: 'found', counted: 2, costUsd: 0, note: '' }
    })
    const done = await researchPhase(env(new BudgetBook(0, 0, 0.1)).e)
    expect(done.map((d) => d.family)).toEqual(['Shampoo'])
    expect(research).toHaveBeenCalledTimes(1)
  })
})
