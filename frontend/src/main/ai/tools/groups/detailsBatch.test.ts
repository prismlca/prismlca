import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import type { ToolCtx } from '../context'
import { TOOL_BY_NAME } from '..'
import { createToolSession, type ApiRaw } from '../../execute'
import { inspectedKey } from '../advice/hotspots'
import { EXTERNAL_ANSWER_CHARS, EXTERNAL_MAX_CODES } from './detailsBatch'

const ctxWith = (
  api: (method: string, path: string) => Promise<unknown>,
  inspected?: Set<string>
): ToolCtx => ({
  api: api as ToolCtx['api'],
  ui: async () => ({}),
  activeDb: 'Bottle',
  inspected
})

describe('get_process_details reads a code from the one background that has it (V470)', () => {
  it('asks for the fallback, records the dataset where it was found and keeps the note in a summary', async () => {
    const paths: string[] = []
    const inspected = new Set<string>()
    const out = JSON.parse(
      String(
        await TOOL_BY_NAME.get_process_details.run(
          { code: 'gran', summary: true },
          ctxWith(async (_m, path) => {
            paths.push(path)
            return {
              found_in: 'bg-db',
              found_in_note: "Not in 'Bottle' — this is the dataset with that code in 'bg-db'.",
              activity: { database: 'bg-db', code: 'gran', name: 'widget granulate' },
              exchanges: []
            }
          }, inspected)
        )
      )
    )
    expect(paths[0]).toBe(
      '/api/v1/model/activity?database=Bottle&code=gran&background_fallback=true&summary=true'
    )
    expect(out.found_in).toBe('bg-db')
    expect(out.found_in_note).toContain("'bg-db'")
    // The hotspot check matches on where the dataset really is, not on the model the call defaulted to.
    expect([...inspected]).toEqual([inspectedKey('bg-db', 'gran')])
  })

  it('keeps the review detail beside the fallback', async () => {
    const paths: string[] = []
    await TOOL_BY_NAME.get_process_details.run(
      { database: 'bg-db', code: 'gran', detail: 'review' },
      ctxWith(async (_m, path) => (paths.push(path), { activity: {}, exchanges: [] }))
    )
    expect(paths[0]).toBe(
      '/api/v1/model/activity?database=bg-db&code=gran&background_fallback=true&detail=review'
    )
  })
})

describe('get_process_details batch (V470 b)', () => {
  const notFound: ApiRaw = async (_m, path) =>
    /code=gran2?&/.test(path)
      ? { status: 200, body: { activity: { name: 'widget granulate' }, exchanges: [] } }
      : {
          status: 404,
          body: {
            error: { message: "Activity 'x' not found in 'Bottle'.", hint: 'Check the activity code.' }
          }
        }
  const session = () =>
    createToolSession({ apiRaw: notFound, headers: () => ({}), ui: async () => ({}), activeDb: 'Bottle' })

  it('fails as a call when every code failed, naming the key the tool does not have', async () => {
    // The observed call: the `database` key arrived with debris glued on, every code was looked up in the
    // model, and the batch still read "ok".
    const oc = await session().run(
      'get_process_details',
      JSON.stringify({ "database'__]_[r": 'bg-db', codes: ['aaa', 'bbb'] })
    )
    expect(oc.ok).toBe(false)
    const error = oc.ok ? '' : oc.error
    expect(error).toContain('None of the 2 codes could be read')
    expect(error).toContain('aaa: ')
    expect(error).toContain(`this tool has no "database'__]_[r"`)
  })

  it('keeps the answers of a partial failure and names the stray key in it', async () => {
    const oc = await session().run(
      'get_process_details',
      JSON.stringify({ databse: 'bg-db', codes: ['gran', 'bbb'] })
    )
    expect(oc.ok).toBe(true)
    const r = JSON.parse(oc.ok ? oc.result : '{}')
    expect(r.results).toHaveLength(2)
    expect(r.results[0].activity.name).toBe('widget granulate')
    expect(r.hint).toContain('1 of 2 read — 1 could not be: bbb.')
    expect(r.hint).toContain('This tool has no "databse"')
  })

  it('counts a partial failure in front of the answers, and the trace counts it too', async () => {
    // One code a character short among datasets of thousands of characters each: its entry carried the
    // reason, nothing in front said one was missing, and the call read "ok".
    const oc = await session().run('get_process_details', JSON.stringify({ codes: ['gran', 'bbb', 'gran2'] }))
    expect(oc.ok).toBe(true)
    const text = oc.ok ? oc.result : ''
    const r = JSON.parse(text)
    expect([r.total, r.read, r.failed]).toEqual([3, 2, 1])
    expect(r.not_read).toEqual(['bbb'])
    expect(r.hint).toContain('2 of 3 read — 1 could not be: bbb.')
    expect(r.hint).not.toContain('This tool has no')
    expect(r.results[1].error).toContain('not found')
    // In front: a reader that stops after the first dataset has already seen the count.
    expect(text.indexOf('"not_read"')).toBeLessThan(text.indexOf('"results"'))
    expect(oc.ok && oc.itemsFailed).toBe(1)
  })

  it('says nothing extra when all codes were read', async () => {
    const oc = await session().run('get_process_details', JSON.stringify({ codes: ['gran'] }))
    const r = JSON.parse(oc.ok ? oc.result : '{}')
    expect(r.hint).toBeUndefined()
    expect(r.not_read).toBeUndefined()
    expect([r.total, r.read, r.failed]).toEqual([1, 1, 0])
    expect(oc.ok && oc.itemsFailed).toBeUndefined()
  })
})

describe('get_process_details batch for an external agent', () => {
  // A dataset per code whose size the code sets: "big" carries a 9,000-character comment, "small" 1,000,
  // "huge" 40,000 — the size of one dataset with ninety exchanges; "n12345x3" a comment of 12,345.
  const sizes: Record<string, number> = { big: 9_000, small: 1_000, huge: 40_000, near: 25_700 }
  const api = async (_m: string, path: string): Promise<unknown> => {
    const code = /code=([^&]+)/.exec(path)![1]
    if (code.startsWith('gone')) throw new Error(`Activity '${code}' not found in 'bg-db'.`)
    const kind = code.replace(/\d+$/, '')
    const sized = /^n(\d+)x\d+$/.exec(code)
    const chars = sized ? Number(sized[1]) : sizes[kind]
    return { activity: { code, name: `${kind} dataset`, comment: 'x'.repeat(chars) }, exchanges: [] }
  }
  const run = async (
    codes: string[],
    external: boolean,
    inspected = new Set<string>()
  ): Promise<{ text: string; r: any }> => {
    const ctx = { ...ctxWith(api, inspected), external }
    const text = String(await TOOL_BY_NAME.get_process_details.run({ database: 'bg-db', codes }, ctx))
    return { text, r: JSON.parse(text) }
  }
  const many = ['big1', 'big2', 'big3', 'big4', 'big5', 'big6', 'big7', 'big8']

  it('carries whole datasets up to one answer and names the rest for the next call', async () => {
    const { text, r } = await run(many, true)
    expect(text.length).toBeLessThanOrEqual(EXTERNAL_ANSWER_CHARS)
    // Two of 9,000 fit, a third would not; every code keeps its place under "results".
    expect([r.total, r.read, r.failed, r.deferred]).toEqual([8, 2, 0, 6])
    expect(r.results.map((x: any) => x.code)).toEqual(many)
    expect(r.results[0].activity.comment).toHaveLength(9_000)
    expect(r.results[2]).toEqual({ code: 'big3', deferred: true })
    expect(r.next_codes).toEqual(many.slice(2))
    expect(r.hint).toContain('This answer carries 2 of the 8 datasets whole. The other 6')
    expect(r.hint).toContain('"codes" set to "next_codes"')
    // Not asked with summary=true: the note says when it would fit more.
    expect(r.hint).toContain('summary=true fits many more')
    // In front: a reader that stops after the first dataset has already seen that some wait.
    expect(text.indexOf('"next_codes"')).toBeLessThan(text.indexOf('"results"'))
  })

  it('reads on with next_codes until every code has come once', async () => {
    const seen: string[] = []
    let codes = many
    for (let call = 0; call < 8 && codes.length; call++) {
      const { r } = await run(codes, true)
      seen.push(...r.results.filter((x: any) => !x.deferred).map((x: any) => x.code))
      codes = r.next_codes ?? []
    }
    expect(seen).toEqual(many)
  })

  it('lets a smaller dataset take the room a larger one left, and one over budget comes on its own', async () => {
    const { text, r } = await run(['huge1', 'small1', 'huge2', 'small2'], true)
    expect(text.length).toBeLessThanOrEqual(EXTERNAL_ANSWER_CHARS)
    expect(r.results.map((x: any) => x.deferred === true)).toEqual([true, false, true, false])
    expect(r.next_codes).toEqual(['huge1', 'huge2'])
    // Neither fits beside what waits: the smaller comes anyway — the one case over budget — so the next
    // call gets further, and the last comes alone, as one code always did.
    const second = await run(r.next_codes, true)
    expect([second.r.read, second.r.next_codes]).toEqual([1, ['huge2']])
    const third = await run(second.r.next_codes, true)
    expect([third.r.read, third.r.deferred]).toEqual([1, undefined])
  })

  it('holds the budget when the first dataset fits alone but not beside the note on what waits', async () => {
    // 25,700 characters fit one answer; with the stub, next_codes and the note for a second code they do not.
    const { text, r } = await run(['near1', 'small1'], true)
    expect(text.length).toBeLessThanOrEqual(EXTERNAL_ANSWER_CHARS)
    expect(r.next_codes).toEqual(['near1'])
    const next = await run(r.next_codes, true)
    expect(next.text.length).toBeLessThanOrEqual(EXTERNAL_ANSWER_CHARS)
    expect(next.r.read).toBe(1)
  })

  it('lets one nearly answer-long dataset come beside the list of what waits, and no more than that', async () => {
    // Each fits alone, neither beside the note on the other: the smaller comes anyway rather than an
    // answer that carries nothing — over budget by the list of what waits, and the next call fits.
    const { text, r } = await run(['near1', 'near2'], true)
    expect([r.read, r.next_codes]).toEqual([1, ['near2']])
    const list = JSON.stringify({ deferred: 1, next_codes: r.next_codes, hint: r.hint, stub: r.results[1] })
    expect(text.length).toBeLessThanOrEqual(EXTERNAL_ANSWER_CHARS + list.length)
    const next = await run(r.next_codes, true)
    expect(next.text.length).toBeLessThanOrEqual(EXTERNAL_ANSWER_CHARS)
    // At the most codes one call takes, with codes as long as ecoinvent's, the list stays within 5,500.
    const codes = Array.from({ length: EXTERNAL_MAX_CODES }, (_, i) => `near${String(i).padStart(28, '0')}`)
    const most = await run(codes, true)
    expect(most.r.read).toBe(1)
    expect(most.text.length).toBeLessThanOrEqual(EXTERNAL_ANSWER_CHARS + 5_500)
  })

  it('never runs over the budget for datasets that fit one answer, and reads each code exactly once', async () => {
    // Up to the most codes one call takes, sized 500–20,000 characters: room for every stub and note.
    let seed = 7
    const rand = (): number => (seed = (seed * 48271) % 2147483647) / 2147483647
    for (let round = 0; round < 20; round++) {
      const all = Array.from(
        { length: 1 + Math.floor(rand() * EXTERNAL_MAX_CODES) },
        (_, i) => `n${500 + Math.floor(rand() * 19_500)}x${i}`
      )
      const seen: string[] = []
      let codes = all
      for (let call = 0; call < 200 && codes.length; call++) {
        const { text, r } = await run(codes, true)
        expect(text.length).toBeLessThanOrEqual(EXTERNAL_ANSWER_CHARS)
        expect(r.results.map((x: any) => x.code)).toEqual(codes)
        seen.push(...r.results.filter((x: any) => !x.deferred).map((x: any) => x.code))
        codes = r.next_codes ?? []
      }
      expect([...seen].sort()).toEqual([...all].sort())
    }
  })

  it('takes at most fifty codes from an external agent, and refuses more before reading any', async () => {
    const paths: string[] = []
    const ctx = { ...ctxWith(async (m, p) => (paths.push(p), api(m, p))), external: true }
    const codes = Array.from({ length: EXTERNAL_MAX_CODES + 1 }, (_, i) => `small${i}`)
    await expect(TOOL_BY_NAME.get_process_details.run({ database: 'bg-db', codes }, ctx)).rejects.toThrow(
      /51 codes in one call, and this tool takes at most 50 here/
    )
    expect(paths).toEqual([])
    // The chat has no such limit.
    const chat = JSON.parse(
      String(await TOOL_BY_NAME.get_process_details.run({ database: 'bg-db', codes }, ctxWith(api)))
    )
    expect(chat.read).toBe(EXTERNAL_MAX_CODES + 1)
  })

  it('keeps every failure in the answer and counts both kinds of missing code apart', async () => {
    const { text, r } = await run(['big1', 'gone1', 'big2', 'big3', 'big4'], true)
    expect(text.length).toBeLessThanOrEqual(EXTERNAL_ANSWER_CHARS)
    expect([r.total, r.read, r.failed, r.deferred]).toEqual([5, 2, 1, 2])
    expect(r.not_read).toEqual(['gone1'])
    expect(r.next_codes).toEqual(['big3', 'big4'])
    expect(r.results[1].error).toContain('not found')
    expect(r.hint).toContain('2 of 5 read — 1 could not be: gone1.')
    expect(r.hint).toContain('The other 2 would have made it longer')
  })

  it('counts only the datasets the answer carried as opened', async () => {
    const inspected = new Set<string>()
    await run(['big1', 'big2', 'big3'], true, inspected)
    expect([...inspected]).toEqual([inspectedKey('bg-db', 'big1'), inspectedKey('bg-db', 'big2')])
  })

  it('answers the chat whole: its own result budget fits a batch to the chat model', async () => {
    const inspected = new Set<string>()
    const { r } = await run(many, false, inspected)
    expect([r.read, r.deferred, r.next_codes, r.hint]).toEqual([8, undefined, undefined, undefined])
    expect(inspected.size).toBe(8)
  })

  it('leaves a batch that fits as it always was', async () => {
    const { r } = await run(['big1', 'small1'], true)
    expect([r.total, r.read, r.failed]).toEqual([2, 2, 0])
    expect(Object.keys(r)).toEqual(['total', 'read', 'failed', 'results'])
  })

  it('holds an answer to the same size as report_read does', () => {
    const py = readFileSync(
      join(__dirname, '../../../../../../backend/src/prism_lca/engine/report_reading.py'),
      'utf8'
    )
    const m = /^ANSWER_CHARS = ([\d_]+)$/m.exec(py)
    expect(Number(m?.[1].replace(/_/g, ''))).toBe(EXTERNAL_ANSWER_CHARS)
  })
})

describe('list_activities consumers (V484)', () => {
  it('passes whole_database only when it was asked for', async () => {
    const paths: string[] = []
    const ctx = ctxWith(async (_m, path) => (paths.push(path), { count: 0, consumers: [] }))
    await TOOL_BY_NAME.list_activities.run({ consumes_database: 'bg-db', consumes_code: 'gran' }, ctx)
    await TOOL_BY_NAME.list_activities.run(
      { database: 'bg-db', consumes_database: 'bg-db', consumes_code: 'treat', whole_database: true },
      ctx
    )
    expect(paths[0]).toBe('/api/v1/model/consumers/Bottle?input_database=bg-db&input_code=gran')
    expect(paths[1]).toBe(
      '/api/v1/model/consumers/bg-db?input_database=bg-db&input_code=treat&whole_database=true'
    )
  })
})
