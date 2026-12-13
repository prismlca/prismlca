import { afterEach, describe, expect, it } from 'vitest'
import { modelForActive } from '../ipc/shared'
import { getModels } from './models'
import { setActiveProvider } from './providers/state'
import { RETIRED_MODELS, successorOf } from './retiredModels'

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

  it('never chain: a successor is not itself retired', () => {
    for (const successor of Object.values(RETIRED_MODELS)) expect(RETIRED_MODELS[successor]).toBeUndefined()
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
    setActiveProvider('openai')
    expect(modelForActive('gpt-6.1-sol')).toBe('gpt-6.2-sol')
    setActiveProvider('google')
    expect(modelForActive('gemini-4-argon')).toBe('gemini-4-carbon')
  })
})
