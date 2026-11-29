import { describe, expect, it, vi } from 'vitest'
import { chat } from '../test/fakeStream'

// The models module replaced the way research-eval.test.ts replaces it under PRISM_EVAL_EFFORT.
vi.mock('../models', async (importOriginal) => {
  const { withResearchEffort } = await import('./effort')
  return withResearchEffort(await importOriginal<typeof import('../models')>(), 'medium')
})
vi.mock('../client', async () => (await import('../test/fakeStream')).clientModuleMock())
chat.alwaysDelta = true

const { legEffort } = await import('../subagent')
const { researchBom } = await import('../researchBom')
const { effortFor } = await import('./effort')

describe('the research eval effort switch, at the legs', () => {
  it('is the effort every request of a research call goes out with', async () => {
    for (const id of ['z-ai/glm-5.3-flash', 'tencent/hy4', 'xiaomi/mimo-v2.6-pro'])
      expect(legEffort(id)).toBe('medium')
    chat.seen.length = 0
    chat.fallbackText = '{"items": [{"component": "frame", "mass_kg": 6, "source_url": "https://e.org"}]}'
    await researchBom({ product: 'rack', components: ['frame', 'shelves'], model: 'z-ai/glm-5.3-flash' })
    expect(chat.seen.length).toBeGreaterThan(0)
    expect(chat.seen.map((c) => c.reasoningEffort)).toEqual(chat.seen.map(() => 'medium'))
  })

  it('refuses a run whose model the effort cannot reach', () => {
    expect(effortFor('z-ai/glm-5.3-flash', 'medium', legEffort)).toBe('medium')
    expect(effortFor('some-lab/uncatalogued-model', undefined, legEffort)).toBeUndefined()
    expect(() => effortFor('some-lab/uncatalogued-model', 'medium', legEffort)).toThrow(
      /PRISM_EVAL_EFFORT=medium does not reach some-lab\/uncatalogued-model: its legs run at low/
    )
  })
})
