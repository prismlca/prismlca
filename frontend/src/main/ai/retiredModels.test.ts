import { afterEach, describe, expect, it } from 'vitest'
import { modelForActive } from '../ipc/shared'
import { getModels } from './models'
import { setActiveProvider } from './providers/state'
import { RETIRED_BY_SCHEMA, RETIRED_MODELS, successorOf } from '../../shared/retiredModels'

describe('retired catalogue rows', () => {
  const rows = getModels()

  it('have left the catalogue, and each successor is a row on the same route', () => {
    for (const [old, successor] of Object.entries(RETIRED_MODELS)) {
      expect(
        rows.some((m) => m.id === old),
        old
      ).toBe(false)
      const next = rows.find((m) => m.id === successor)
      expect(next, `${old} → ${successor}`).toBeDefined()
      // An OpenRouter id (vendor/model) moves to an OpenRouter row, a direct id to a direct row.
      expect(next!.id.includes('/'), `${old} → ${successor}`).toBe(old.includes('/'))
    }
  })

  it('list each id in one group only, so that the whole table and its groups agree', () => {
    const ids = Object.values(RETIRED_BY_SCHEMA).flatMap((group) => Object.keys(group))
    expect(new Set(ids).size).toBe(ids.length)
    expect(Object.keys(RETIRED_MODELS).sort()).toEqual([...ids].sort())
  })

  it('never chain: a successor is not itself retired', () => {
    // When a successor retires, the entries that named it move on with it — Gemini 3.8 Flash went to
    // Hydrogen and now goes to Helium — so one lookup always lands on a row of today's catalogue.
    for (const successor of Object.values(RETIRED_MODELS)) expect(RETIRED_MODELS[successor]).toBeUndefined()
    expect(RETIRED_MODELS['google/gemini-3.8-flash']).toBe(RETIRED_MODELS['google/gemini-4-hydrogen'])
    expect(RETIRED_MODELS['gemini-3.8-flash']).toBe(RETIRED_MODELS['gemini-4-hydrogen'])
  })

  it('share a successor across schema groups only where a chain was flattened', () => {
    // settings.ts migrates newest group first, which keeps the stepwise result for a flattened chain: the
    // row the successor replaced directly keeps its choices. Two unrelated rows retired to one successor
    // in different groups would want the older group first, as a stepwise upgrade moved it first. Such a
    // pair needs its precedence decided in settings.ts before it is added here.
    const flattened = new Set(['google/gemini-helium', 'gemini-helium'])
    const groupsOf = new Map<string, Set<string>>()
    for (const [schema, group] of Object.entries(RETIRED_BY_SCHEMA))
      for (const successor of Object.values(group))
        groupsOf.set(successor, (groupsOf.get(successor) ?? new Set()).add(schema))
    const shared = [...groupsOf].filter(([, groups]) => groups.size > 1).map(([successor]) => successor)
    expect(shared.filter((successor) => !flattened.has(successor))).toEqual([])
  })

  it('stand for their successor, unless someone added the old id back as a model of their own', () => {
    expect(successorOf('openai/gpt-6-astra', rows)).toBe('openai/gpt-6.3-astra')
    expect(successorOf('z-ai/glm-5.3', rows)).toBe('z-ai/glm-5.3')
    expect(successorOf('openai/gpt-6-astra', [...rows, { id: 'openai/gpt-6-astra' }])).toBe(
      'openai/gpt-6-astra'
    )
  })
})

describe('a retired id stored outside settings.json (an orchestration profile, a frozen run)', () => {
  afterEach(() => setActiveProvider('openrouter'))

  it('resolves to the successor on every route, not to the default', () => {
    setActiveProvider('openrouter')
    expect(modelForActive('openai/gpt-6-astra')).toBe('openai/gpt-6.3-astra')
    expect(modelForActive('moonshotai/kimi-k3')).toBe('moonshotai/kimi-k3.1-pro')
    // Flash moved to Hydrogen, which has retired in turn: both read as Helium, never as Hydrogen.
    expect(modelForActive('google/gemini-3.8-flash')).toBe('google/gemini-helium')
    expect(modelForActive('google/gemini-4-hydrogen')).toBe('google/gemini-helium')
    // A direct id is no OpenRouter choice: its successor is a direct row, which reads as not set here.
    expect(modelForActive('gemini-3.8-flash')).toBe('')
    expect(modelForActive('anthropic/claude-sonnet-5.5')).toBe('anthropic/claude-sonnet-5.6')
    expect(modelForActive('anthropic/claude-opus-5.5')).toBe('anthropic/claude-opus-5.6')
    setActiveProvider('anthropic')
    expect(modelForActive('claude-sonnet-5-5')).toBe('claude-sonnet-5-6')
    expect(modelForActive('claude-opus-5-5')).toBe('claude-opus-5-6')
    setActiveProvider('openai')
    expect(modelForActive('gpt-6.1-sol')).toBe('gpt-6.2-sol')
    setActiveProvider('google')
    expect(modelForActive('gemini-4-argon')).toBe('gemini-4-carbon')
    expect(modelForActive('gemini-3.8-flash')).toBe('gemini-helium')
    expect(modelForActive('gemini-4-hydrogen')).toBe('gemini-helium')
  })
})
