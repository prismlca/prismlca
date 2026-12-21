import { describe, expect, it, vi } from 'vitest'

import type { ToolCtx } from '../context'
import { rangeQuotes, withRangePass, type RangeCheck } from './reviewRange'

const passed = (text: string) => ({ text, outcome: 'ok' as const, reasoning_chars: 0, attempts: 1, ms: 1 })

const check: RangeCheck = {
  system: 'SECOND PASS',
  dossier: (d, r) => `${d}\n${r}\nRANGE`,
  where: 'the result lies far above what those studies give',
  attachment: 'ABOUT THE FINDING'
}
const DOSSIER = 'Inputs: 2.5 kg PET bottle [polyethylene terephthalate, granulate]; 0.3 kg water.'

describe('the range’s second review pass', () => {
  it('appends the cause it quotes as the next finding, in the program’s words, with what goes to the builder', async () => {
    const review = vi.fn(async (_o: { dossier: string; system?: string }) =>
      passed('Reference range: "2.5 kg PET bottle" — far above the 1–4.7 kg CO2-Eq per l the studies give.')
    )
    const ctx = { review, reviewReference: async () => check } as unknown as ToolCtx
    const out = await withRangePass(ctx, 'm', DOSSIER, '[F1] a\n[F12] b')
    expect(review).toHaveBeenCalledWith({
      dossier: `${DOSSIER}\n[F1] a\n[F12] b\nRANGE`,
      system: 'SECOND PASS'
    })
    expect(out.text).toBe(
      `[F1] a\n[F12] b\n\n[F13] Reference range: compared with published studies of this kind of product, the reviewer ` +
        'points to “2.5 kg PET bottle” as the likely cause; the result lies far above what those studies give.'
    )
    // What the reviewer wrote beside its quote — the range's figures here — never reaches the builder.
    expect(out.text).not.toMatch(/4\.7|1–/)
    expect(out.attachment).toBe('ABOUT THE FINDING')
  })

  it('adds nothing without a quoted cause, without a second look, or when the pass fails', async () => {
    const answering = (text: string) =>
      ({ review: async () => passed(text), reviewReference: async () => check }) as unknown as ToolCtx
    expect(await withRangePass(answering('NONE'), 'm', DOSSIER, 'R')).toEqual({ text: 'R' })
    // A cause in its own words, or a quote the dossier does not hold, is no quote.
    expect(
      await withRangePass(answering('Reference range: the bottle is heavy.'), 'm', DOSSIER, 'R')
    ).toEqual({
      text: 'R'
    })
    expect(
      await withRangePass(answering('Reference range: "results of 2 to 4 kg CO2e/kg"'), 'm', DOSSIER, 'R')
    ).toEqual({ text: 'R' })
    const inside = { review: vi.fn(), reviewReference: async () => null } as unknown as ToolCtx
    expect(await withRangePass(inside, 'm', 'D', 'R')).toEqual({ text: 'R' })
    expect(inside.review).not.toHaveBeenCalled()
    const failed = {
      review: async () => ({
        ...passed('Reference range: "2.5 kg PET bottle"'),
        outcome: 'timeout' as const
      }),
      reviewReference: async () => check
    } as unknown as ToolCtx
    expect(await withRangePass(failed, 'm', DOSSIER, 'R')).toEqual({ text: 'R' })
    // The pass throws (its spending tripped): the first review stands.
    const thrown = {
      review: async () => Promise.reject(new Error('spending limit')),
      reviewReference: async () => check
    } as unknown as ToolCtx
    expect(await withRangePass(thrown, 'm', DOSSIER, 'R')).toEqual({ text: 'R' })
    const broken = {
      review: vi.fn(),
      reviewReference: async () => Promise.reject(new Error('backend'))
    } as unknown as ToolCtx
    expect(await withRangePass(broken, 'm', 'D', 'R')).toEqual({ text: 'R' })
    // A chat has no policy: never a second pass.
    expect(await withRangePass({ review: vi.fn() } as unknown as ToolCtx, 'm', 'D', 'R')).toEqual({
      text: 'R'
    })
  })

  it('reads the quotes however the line is dressed, matching the dossier’s words loosely, two at most', () => {
    const ev = `${DOSSIER}\nFilling: 3 MJ heat [heat, district or industrial, natural gas]; transport 2000 km by air.`
    expect(rangeQuotes('**Reference range:** “3 MJ heat” in “Filling”', ev)).toEqual(['3 MJ heat', 'Filling'])
    expect(rangeQuotes('- [F4] Reference range: "Transport  2000 km by AIR"', ev)).toEqual([
      'Transport 2000 km by AIR'
    ])
    expect(rangeQuotes('Reference range: "2.5 kg PET bottle", "0.3 kg water", "3 MJ heat"', ev)).toEqual([
      '2.5 kg PET bottle',
      '0.3 kg water'
    ])
    expect(rangeQuotes('NONE', ev)).toBeNull()
    expect(rangeQuotes('The result is far above the reference range: "2.5 kg PET bottle".', ev)).toBeNull()
  })
})
