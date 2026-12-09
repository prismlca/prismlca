import { describe, expect, it } from 'vitest'
import { RULE_SCHEMA, ruleAsOffered, ruleFor } from './paramRule'

describe('the rule the assistant gives a new parameter', () => {
  it('offers no list of values, only the switch', () => {
    expect(RULE_SCHEMA.properties.kind.enum).toEqual(['positive', 'negative', 'range', 'switch'])
    expect(Object.keys(RULE_SCHEMA.properties)).not.toContain('values')
  })

  it('stores the switch as the list 0, 1 and passes the others through', () => {
    expect(ruleFor({ kind: 'switch' })).toEqual({ kind: 'list', values: [0, 1] })
    expect(ruleFor({ kind: 'range', min: 0, max: 1 })).toEqual({ kind: 'range', min: 0, max: 1 })
    expect(ruleFor({ kind: 'positive' })).toEqual({ kind: 'positive' })
  })

  it('reads a rule a model sent as a JSON string, and leaves an absent one absent', () => {
    expect(ruleFor('{"kind":"switch"}')).toEqual({ kind: 'list', values: [0, 1] })
    expect(ruleFor(undefined)).toBeUndefined()
    expect(ruleFor(null)).toBeUndefined()
  })
})

describe('a stored rule as the assistant reads it back', () => {
  it('shows the list 0, 1 as the switch it can write, so copying a parameter is not refused', () => {
    expect(ruleAsOffered({ kind: 'list', values: [0, 1] })).toEqual({ kind: 'switch' })
    expect(ruleAsOffered({ kind: 'list', values: [1, 0] })).toEqual({ kind: 'switch' })
    expect(ruleFor(ruleAsOffered({ kind: 'list', values: [0, 1] }))).toEqual({ kind: 'list', values: [0, 1] })
  })

  it('leaves every other rule as stored', () => {
    expect(ruleAsOffered({ kind: 'list', values: [0.25, 0.5, 0.75] })).toEqual({
      kind: 'list',
      values: [0.25, 0.5, 0.75]
    })
    expect(ruleAsOffered({ kind: 'range', min: 0, max: 1 })).toEqual({ kind: 'range', min: 0, max: 1 })
    expect(ruleAsOffered(undefined)).toBeUndefined()
  })
})

describe('list_parameters', () => {
  it('reads a stored switch back as "switch", in every form of its answer', async () => {
    const { TOOL_BY_NAME } = await import('./registry')
    const stored = [
      { name: 'sw_refill', rule: { kind: 'list', values: [0, 1] }, allowed: '0 or 1', used_by_count: 2 },
      { name: 'share', rule: { kind: 'range', min: 0, max: 1 }, used_by_count: 0 }
    ]
    const ctx = { api: async () => stored, ui: async () => ({}), activeDb: 'm' } as any
    const run = async (a: Record<string, unknown>) =>
      JSON.parse(String(await TOOL_BY_NAME['list_parameters'].run(a, ctx)))
    expect((await run({}))[0].rule).toEqual({ kind: 'switch' })
    expect((await run({}))[1].rule).toEqual({ kind: 'range', min: 0, max: 1 })
    const withUsage = await run({ with_usage: true })
    expect(withUsage.parameters[0].rule).toEqual({ kind: 'switch' })
    expect(withUsage.unused).toEqual(['share'])
  })
})
