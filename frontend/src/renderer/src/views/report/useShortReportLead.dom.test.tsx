import { beforeEach, describe, expect, it } from 'vitest'
import { act, renderHook } from '@testing-library/react'
import { useState } from 'react'
import useShortReportLead from './useShortReportLead'

const ACID = 'CML / acidification / a'
const GWP = 'CML / climate change / gwp'
const EUT = 'CML / eutrophication / e'
const methods = [ACID, GWP, EUT].map((k) => ({
  method: k.split(' / '),
  name: k,
  unit: 'u',
  recommended: true
}))

/** The rail as far as the lead goes: its picks, and the hook between them and the picker. */
function useRail(initial: string[]) {
  const [picked, setPicked] = useState(initial)
  return { picked, ...useShortReportLead(picked, methods, setPicked) }
}

describe('the short report’s leading indicator', () => {
  beforeEach(() => localStorage.clear())

  it('stays the default over two separate picks until the author chooses', () => {
    const { result } = renderHook(() => useRail([]))
    act(() => result.current.pick([ACID]))
    expect(result.current.picked).toEqual([ACID])
    // A second visit to the picker: climate change now leads, though acidification came first.
    act(() => result.current.pick([ACID, GWP]))
    expect(result.current.picked[0]).toBe(GWP)
  })

  it('keeps a lead the author chose while more are added', () => {
    const { result } = renderHook(() => useRail([]))
    act(() => result.current.pick([ACID, GWP]))
    act(() => result.current.choose(ACID))
    act(() => result.current.pick([ACID, GWP, EUT]))
    expect(result.current.picked[0]).toBe(ACID)
  })

  it('leaves picks from before the choice was recorded as they are', () => {
    const { result } = renderHook(() => useRail([ACID, GWP]))
    act(() => result.current.pick([ACID, GWP, EUT]))
    expect(result.current.picked[0]).toBe(ACID)
  })
})
