import { beforeEach, describe, expect, it, vi } from 'vitest'

/**
 * Sorting knowledge entries by family: what goes out, what an answer becomes, and what a run's sorter does when a
 * worker writes, the budget ends or the provider fails — an entry without an answer stays open, the run goes on.
 */
const stored = { orchestrationEnabled: true, matchModel: '', maxTokens: 30_000, maxCostUsd: 0 }
vi.mock('electron', () => ({ ipcMain: { handle: () => undefined } }))
vi.mock('../settings', () => ({ getSettings: () => stored }))
vi.mock('../ai/roleDefaults', () => ({ providerDefaults: () => ({ match: 'default/small' }) }))
vi.mock('../ipc/shared', () => ({ modelForActive: (id?: string) => id ?? '' }))

type Opts = {
  model: string
  messages: { content: string }[]
  onCost: (model: string, sample: unknown) => void
  onFinish: () => void
}
const asked: Opts[] = []
let answer: (o: Opts, n: number) => string | Promise<string>
vi.mock('../ai/stream', () => ({
  collectText: async (o: Opts) => {
    asked.push(o)
    const n = asked.length
    const text = await answer(o, n)
    o.onCost(o.model, { cost: 0.01, prompt: 100, completion: 10, requestId: `gen-${n}` })
    o.onFinish()
    return text
  }
}))

const { RunSorter, openQuestions } = await import('./knowledgeSorting')
const { sortAnswers, sortMessage } = await import('./knowledgeSortingPrompt')
const { BudgetBook } = await import('./costs')

const family = (name: string) => ({ name, examples: [`${name} A`], state: `s-${name}` })
const entry = (id: string, home: string | null = 'Shampoo') => ({
  id,
  version: 1,
  home,
  topic: 'Cap material',
  statement: 'PP (0123456789abcdef0123456789abcdef).',
  scope: { material: 'PP' }
})
const families = [family('Soap'), family('Candle')]

describe('one question', () => {
  it('shows the entry without dataset codes, its home and every other family by number', () => {
    const text = sortMessage({ kind: 'entry', entry: entry('K-0001'), families })
    expect(text).toContain('Cap material: PP')
    expect(text).not.toContain('0123456789abcdef')
    expect(text).toContain('[only for material PP]')
    expect(text).toContain('Written in the family: Shampoo')
    expect(text).toContain('1. Soap (e.g. Soap A)\n2. Candle (e.g. Candle A)')
  })

  it('reads the lists by number, and a family that is also unsure is no clear no', () => {
    const q = { kind: 'entry' as const, entry: entry('K-0001'), families }
    const [a] = sortAnswers('{"reason":"r","concerns":[1,9],"unsure":[2],"not":[2]}', q)!
    expect(a).toMatchObject({ asked: ['Soap', 'Candle'], concerns: ['Soap'], excluded: [], reason: 'r' })
    expect(sortAnswers('{"concerns":"every"}', q)![0].every).toBe(true)
    expect(sortAnswers('{"general":true,"concerns":[],"not":[]}', q)![0].every).toBe(true)
    expect(sortAnswers('no idea', q)).toBeNull()
    expect(sortAnswers('{"reason":"r","general":false}', q)).toBeNull()
  })

  it('turns an answer about one family into one per entry', () => {
    const q = { kind: 'family' as const, family: families[0], entries: [entry('K-0001'), entry('K-0002')] }
    expect(sortAnswers('{"concerns":[2],"not":[1]}', q)).toEqual([
      expect.objectContaining({ id: 'K-0001', asked: ['Soap'], concerns: [], excluded: ['Soap'] }),
      expect.objectContaining({ id: 'K-0002', asked: ['Soap'], concerns: ['Soap'], excluded: [] })
    ])
  })
})

describe("a run's sorter", () => {
  let open: string[]
  let recorded: { model: string; states: object; answers: { id: string }[] }[]
  let booked: { run_id: string; cost_usd: number }[]
  let kind: string
  let sources: string[] | undefined
  let taking: boolean
  let reads: number
  let refuse: number

  const api = async (method: string, path: string, body?: any): Promise<{ status: number; body: any }> => {
    const ok = (b: unknown) => ({ status: 200, body: b })
    if (path.endsWith('/runs/r1')) return ok({ id: 'r1', portfolio_id: 'p1', kind })
    if (path.endsWith('/profile')) return ok({ body: { allowed_sources: sources, roles: {} } })
    if (path.endsWith('/ledger')) {
      if (refuse > 0) {
        refuse -= 1
        return { status: 500, body: null }
      }
      booked.push(body)
      return ok({ booked: true, spent_usd: booked.length * 0.01 })
    }
    if (method === 'POST') {
      recorded.push(body)
      open = open.filter((id) => !body.answers.some((a: { id: string }) => a.id === id))
      return ok({ taken: 1 })
    }
    reads += 1
    return ok({
      entries: open,
      families: [family('Shampoo'), ...families],
      questions: [],
      texts: Object.fromEntries(open.map((id) => [id, entry(id)]))
    })
  }
  const over = vi.fn()
  const sorter = (budget = 0, stop = new AbortController()) =>
    new RunSorter({
      api: api as never,
      runId: 'r1',
      provider: 'openrouter',
      book: new BudgetBook(budget, 0, 0),
      signal: stop.signal,
      taking: () => taking,
      monthly: () => undefined,
      over,
      onChange: () => undefined
    })

  beforeEach(() => {
    asked.length = 0
    open = ['K-0001']
    recorded = []
    booked = []
    kind = 'build'
    sources = undefined
    taking = true
    reads = 0
    refuse = 0
    over.mockClear()
    answer = () => '{"reason":"r","concerns":[1],"unsure":[],"not":[2]}'
  })

  it('sorts what is open at the start on the classification model, booked with the run', async () => {
    const s = sorter()
    s.start()
    await s.settled()
    expect(asked[0].model).toBe('default/small')
    expect(recorded[0]).toMatchObject({
      states: { Soap: 's-Soap', Candle: 's-Candle' },
      answers: [{ id: 'K-0001', concerns: ['Soap'], excluded: ['Candle'] }]
    })
    expect(booked).toEqual([expect.objectContaining({ run_id: 'r1', cost_usd: 0.01 })])
  })

  it('asks nothing at the start of a run that builds nothing, but sorts what its workers write', async () => {
    kind = 'change'
    const s = sorter()
    s.start()
    await s.settled()
    expect(asked).toHaveLength(0)
    s.wrote()
    await s.settled()
    expect(asked).toHaveLength(1)
  })

  it('takes up an entry written while it sorts, before it is settled', async () => {
    const s = sorter()
    answer = (_o, n) => {
      if (n === 1) {
        open.push('K-0002')
        s.wrote()
      }
      return '{"concerns":[],"not":[1,2]}'
    }
    s.start()
    await s.settled()
    expect(recorded.map((r) => r.answers[0].id)).toEqual(['K-0001', 'K-0002'])
  })

  it('puts an unreadable question once in a run, and a failed one again at the next write', async () => {
    answer = () => 'hm'
    const s = sorter()
    s.start()
    await s.settled()
    s.wrote()
    await s.settled()
    expect(asked).toHaveLength(1)
    expect(open).toEqual(['K-0001'])

    asked.length = 0
    const t = sorter()
    answer = () => Promise.reject(new Error('503'))
    t.start()
    await t.settled()
    answer = () => '{"general":true}'
    t.wrote()
    await t.settled()
    expect(asked).toHaveLength(2)
    expect(open).toEqual([])
  })

  it('stops the run at its budget, and asks nothing once the run takes no more work', async () => {
    open = ['K-0001', 'K-0002', 'K-0003', 'K-0004', 'K-0005', 'K-0006']
    const s = sorter(0.01)
    s.start()
    await s.settled()
    expect(over).toHaveBeenCalled()
    expect(asked.length).toBeLessThanOrEqual(3)

    asked.length = 0
    taking = false
    const t = sorter()
    t.start()
    await t.settled()
    expect(asked).toHaveLength(0)
  })

  it('books again what the backend did not take, and holds the budget against it either way', async () => {
    refuse = 1
    const s = sorter()
    s.start()
    await s.settled()
    expect(booked).toHaveLength(1)
    expect(open).toEqual([])

    open = ['K-0002']
    refuse = 99
    const t = sorter(0.01)
    t.start()
    await t.settled()
    expect(over).toHaveBeenCalled()
  })

  it('asks about many families in several questions', async () => {
    const many = Array.from({ length: 450 }, (_, i) => family(`F${i}`))
    const list = await openQuestions(
      (async () => ({
        status: 200,
        body: { entries: ['K-0001'], families: many, questions: [], texts: { 'K-0001': entry('K-0001') } }
      })) as never,
      'p1'
    )
    expect(list.map((q) => (q.kind === 'entry' ? q.families.length : 0))).toEqual([200, 200, 50])
  })

  it('does not read the base again when nothing was written', async () => {
    const s = sorter()
    s.start()
    await s.settled()
    await s.settled()
    expect(reads).toBe(1)
  })
})
