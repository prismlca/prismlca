import { describe, expect, it, vi } from 'vitest'

const replies: string[] = []
const sent: unknown[] = []
vi.mock('../ai/stream', () => ({
  collectText: async (opts: { messages: unknown; onFinish?: (reason: string) => void }) => {
    sent.push(opts.messages)
    const reply = replies.shift() ?? ''
    // "<reason>|text" ends on that signal, "|text" on none at all (a stream cut short).
    const cut = /^(\w*)\|/.exec(reply)
    if (!cut) opts.onFinish?.('stop')
    else if (cut[1]) opts.onFinish?.(cut[1])
    return cut ? reply.slice(cut[0].length) : reply
  }
}))

import {
  MAX_POINTS,
  checkProfile,
  SYSTEM_PROFILE_CHECK,
  estimateCheckTokens,
  pointsFrom,
  profileCheckMessage
} from './profileCheck'

/**
 * The profile check asks a model where a portfolio's settings do not fit together. What goes out is the
 * settings as a model's reviewer reads them; what comes back is cleaned to what the page can show.
 */

describe('profileCheckMessage', () => {
  it('hands over the settings under the names the Profile page shows, and nothing of a product', () => {
    const profile = { purpose: 'Screening', boundary: 'cradle-to-grave', allowed_sources: ['product data'] }
    const rules = [{ id: 'R1', text: 'Packaging always has its own process.' }]
    expect(profileCheckMessage(profile, rules)).toBe(
      [
        'The settings of the run:',
        '- Purpose: “Screening”',
        '- System boundary: cradle-to-grave',
        '- Allowed sources: product data (no web research)',
        '- Rule R1: Packaging always has its own process.'
      ].join('\n')
    )
  })
})

describe('the prompt', () => {
  it('asks only for what the settings themselves cause, and for one line where they fit', () => {
    expect(SYSTEM_PROFILE_CHECK).toContain('Only what the settings themselves cause.')
    expect(SYSTEM_PROFILE_CHECK).toContain('nothing about a limit the goal itself states openly')
    expect(SYSTEM_PROFILE_CHECK).toContain('If the settings fit together, say so with the one line')
    expect(SYSTEM_PROFILE_CHECK).toContain('reply with the single line: NO POINTS')
    expect(SYSTEM_PROFILE_CHECK).toContain(`At most ${MAX_POINTS} points`)
  })
})

describe('pointsFrom', () => {
  it('reads the points as the prompt asks for them', () => {
    const reply = [
      'POINT',
      'Settings: Purpose; Allowed sources',
      'Problem: The goal  promises more',
      'than the sources can back.',
      'Way out: Allow web research.',
      'Way out: Narrow the purpose.',
      'POINT',
      'Settings: Electricity',
      'Problem: One mix for all stages.',
      'Way out: Use the production mix for manufacturing.'
    ].join('\n')
    expect(pointsFrom(reply)).toEqual([
      {
        settings: ['Purpose', 'Allowed sources'],
        problem: 'The goal promises more than the sources can back.',
        waysOut: ['Allow web research.', 'Narrow the purpose.']
      },
      {
        settings: ['Electricity'],
        problem: 'One mix for all stages.',
        waysOut: ['Use the production mix for manufacturing.']
      }
    ])
  })

  it('reads them through a model’s decoration: numbers, bullets, bold, a fence, a missing POINT line', () => {
    const reply = [
      '```',
      'POINT 1',
      '- **Settings:** Purpose',
      '- **Problem:** Does not fit.',
      '- **Ways out:** Change it.',
      '',
      'Settings: Distribution',
      'Problem: Contradicts the boundary.',
      '```'
    ].join('\n')
    expect(pointsFrom(reply)).toEqual([
      { settings: ['Purpose'], problem: 'Does not fit.', waysOut: ['Change it.'] },
      { settings: ['Distribution'], problem: 'Contradicts the boundary.', waysOut: [] }
    ])
  })

  it('the line that says there are none is an answer: the settings fit', () => {
    expect(pointsFrom('NO POINTS')).toEqual([])
    expect(pointsFrom('No points.\n')).toEqual([])
  })

  it('the word with anything else beside it is no all-clear', () => {
    expect(pointsFrom('NO POINTS\nHowever, the purpose conflicts with the boundary.')).toBeNull()
    expect(pointsFrom('NO POINTS\nPOINT\nSettings: Purpose\nWay out: Change it.')).toBeNull()
    expect(pointsFrom('NO POINTS\nWay out: Change the boundary to include the use phase.')).toBeNull()
    expect(pointsFrom('```\nNO POINTS\n```')).toEqual([])
  })

  it('prose, or points without a problem, is no answer, never "the settings fit"', () => {
    expect(pointsFrom('The settings look fine to me.')).toBeNull()
    expect(pointsFrom('POINT\nSettings: System boundary\nWay out: Change it.')).toBeNull()
    expect(pointsFrom('')).toBeNull()
  })

  it('keeps the number of points and the length of each text small', () => {
    const block = (i: number): string => `POINT\nSettings: Purpose\nProblem: p${i}\nWay out: w`
    const out = pointsFrom(Array.from({ length: 9 }, (_, i) => block(i)).join('\n')) ?? []
    expect(out).toHaveLength(MAX_POINTS)
    expect(out[0]).toEqual({ settings: ['Purpose'], problem: 'p0', waysOut: ['w'] })
    const long = pointsFrom(`Settings: Purpose\nProblem: ${'y'.repeat(2000)}`) ?? []
    expect(long[0].problem).toHaveLength(600)
  })
})

describe('estimateCheckTokens', () => {
  it('counts the text that goes out, and at the high end the second request an unreadable reply costs', () => {
    const t = estimateCheckTokens('x'.repeat(400))
    const once = Math.ceil((SYSTEM_PROFILE_CHECK.length + 400) / 4)
    expect(t.input).toEqual({ low: once, high: once * 2 })
    expect(t.output.low).toBeLessThan(t.output.high)
  })
})

describe('checkProfile', () => {
  const GOOD = 'POINT\nSettings: Purpose\nProblem: does not fit\nWay out: Change it.'
  // Neither points nor the word that there are none.
  const BROKEN = 'I could not decide.'
  const ask = async (...script: string[]): Promise<unknown> => {
    replies.length = 0
    replies.push(...script)
    sent.length = 0
    return checkProfile({ purpose: 'Screening' }, [], { model: 'review/model' })
  }

  it('asks once when the reply can be read', async () => {
    expect(await ask(GOOD)).toEqual([
      { settings: ['Purpose'], problem: 'does not fit', waysOut: ['Change it.'] }
    ])
    expect(sent).toHaveLength(1)
    expect(await ask('NO POINTS')).toEqual([])
    expect(sent).toHaveLength(1)
  })

  it('a reply cut short is no answer: asked for again, and never read as it stands', async () => {
    // Stopped at the reply's ceiling after the first point, and a stream that never ended.
    expect(await ask(`length|${GOOD}`, GOOD)).toHaveLength(1)
    expect(sent).toHaveLength(2)
    expect(await ask('|NO POINTS', '|NO POINTS')).toBeNull()
    // Ended by a filter, or on a signal nobody knows: not a reply that ended on its own.
    expect(await ask('content_filter|NO POINTS', `incomplete|${GOOD}`)).toBeNull()
    expect(sent).toHaveLength(2)
  })

  it('asks a second time for a reply that cannot be read, and no third', async () => {
    expect(await ask(BROKEN, GOOD)).toHaveLength(1)
    expect(sent).toHaveLength(2)
    expect(sent[1]).toEqual(sent[0])
    expect(await ask(BROKEN, BROKEN, GOOD)).toBeNull()
    expect(sent).toHaveLength(2)
  })
})
