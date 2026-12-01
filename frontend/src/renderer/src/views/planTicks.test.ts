import { describe, expect, it } from 'vitest'

import { defaultTicks, mergeTicks, resetTicks, tickChapter, type PlanItem } from './ReportSections'

/** A plan row: only the id and the action decide what `mergeTicks` does. */
const item = (id: string, action: PlanItem['action']): PlanItem =>
  ({ section: { id, kind: 'prose' }, action, why: '' }) as unknown as PlanItem

describe('the write-all plan keeps the ticks the author made while it was checking', () => {
  // The dialog draws at once and re-sorts itself when the staleness check lands, tens of seconds
  // later on an ecoinvent model. Run is disabled until then, so almost every tick is made in that
  // window — and they used to be discarded. Ticking all ten chapters and watching the run start
  // with three is how this was found.
  const provisional = [item('a', 'write'), item('b', 'keep'), item('c', 'keep')]

  it('keeps a chapter the author ticked that the defaults would leave alone', () => {
    expect(mergeTicks({ chosen: ['a', 'b', 'c'], touched: ['b', 'c'] }, provisional)).toEqual(['a', 'b', 'c'])
  })

  it('keeps a chapter the author unticked that the defaults want', () => {
    expect(mergeTicks({ chosen: [], touched: ['a'] }, provisional)).toEqual([])
  })

  it('takes the default for a chapter the fresh plan brought in', () => {
    // 'd' was never on screen, so nothing was decided about it: it follows the default (write).
    const fresh = [...provisional, item('d', 'write'), item('e', 'keep')]
    expect(mergeTicks({ chosen: ['b'], touched: ['a', 'b'] }, fresh)).toEqual(['b', 'd'])
  })

  it('drops a chapter that is gone, without disturbing the rest', () => {
    const fresh = [item('a', 'write'), item('c', 'keep')]
    expect(mergeTicks({ chosen: ['a', 'b', 'c'], touched: ['b', 'c'] }, fresh)).toEqual(['a', 'c'])
  })

  it('leaves a box the author unticked alone when the check finds its chapter out of date', () => {
    // The check found 'b' out of date. The author had ticked it and unticked it again, so it stays
    // unticked — the author's decision outranks a default, which is the whole point of asking first.
    const fresh = [item('a', 'write'), item('b', 'update'), item('c', 'keep')]
    expect(mergeTicks({ chosen: ['a'], touched: ['b'] }, fresh)).toEqual(['a'])
  })

  it('returns the ids in the fresh plan’s order', () => {
    const fresh = [item('c', 'write'), item('a', 'write')]
    expect(mergeTicks({ chosen: ['a', 'c'], touched: ['c'] }, fresh)).toEqual(['c', 'a'])
  })
})

describe('a box nobody clicked follows the finished check', () => {
  // The provisional list is drawn from the last known state. Two chapters read "Keep — up to date"
  // there; the check found a rank changed and a member gone, and both became "Update" — with their
  // boxes still empty, so Run would have updated one chapter of three.
  const provisional = [item('a', 'update'), item('b', 'keep'), item('c', 'keep')]
  const fresh = [item('a', 'update'), item('b', 'update'), item('c', 'update')]

  it('ticks a chapter that turned from Keep to Update', () => {
    const open = { chosen: defaultTicks(provisional), touched: [] }
    expect(mergeTicks(open, fresh)).toEqual(['a', 'b', 'c'])
  })

  it('unticks a chapter that turned from Update to Keep', () => {
    const open = { chosen: defaultTicks(provisional), touched: [] }
    expect(mergeTicks(open, [item('a', 'keep'), item('b', 'keep'), item('c', 'keep')])).toEqual([])
  })

  it('still leaves the boxes the author clicked as they are', () => {
    let open = { items: provisional, chosen: defaultTicks(provisional), touched: [] as string[] }
    open = tickChapter(open, 'b', true)
    open = tickChapter(open, 'b', false) // ticked and unticked again: a decision all the same
    expect(mergeTicks(open, fresh)).toEqual(['a', 'c'])
  })
})

describe('clicking a box and resetting the ticks', () => {
  const items = [item('a', 'update'), item('b', 'keep')]

  it('records a click once, whichever way it goes', () => {
    let open = { items, chosen: ['a'], touched: [] as string[] }
    open = tickChapter(open, 'b', true)
    open = tickChapter(open, 'a', false)
    open = tickChapter(open, 'b', true)
    expect(open.chosen).toEqual(['b'])
    expect(open.touched).toEqual(['b', 'a'])
  })

  it('goes back to the defaults and forgets every click', () => {
    const open = { items, chosen: ['b'], touched: ['a', 'b'] }
    expect(resetTicks(open)).toEqual({ items, chosen: ['a'], touched: [] })
  })
})
