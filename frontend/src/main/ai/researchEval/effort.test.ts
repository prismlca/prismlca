import { describe, expect, it } from 'vitest'
import * as models from '../models'
import { evalEffort, withResearchEffort } from './effort'

describe('the research eval effort switch', () => {
  it('takes an effort the app knows and refuses anything else', () => {
    expect(evalEffort(undefined)).toBeUndefined()
    expect(evalEffort('  ')).toBeUndefined()
    expect(evalEffort(' medium ')).toBe('medium')
    expect(() => evalEffort('mid')).toThrow(/PRISM_EVAL_EFFORT: "mid" is none of/)
  })

  it("sets every row's research effort and leaves the rest of the row as it is", () => {
    const m = withResearchEffort(models, 'medium')
    for (const id of ['z-ai/glm-5.3-flash', 'tencent/hy4', 'xiaomi/mimo-v2.6-pro']) {
      const before = models.findModel(id, 'openrouter')
      expect(before.researchEffort).toBeUndefined()
      expect(m.findModel(id, 'openrouter')).toEqual({ ...before, researchEffort: 'medium' })
    }
  })

  it('hands the module back untouched without an effort', () => {
    expect(withResearchEffort(models, undefined)).toBe(models)
  })
})
