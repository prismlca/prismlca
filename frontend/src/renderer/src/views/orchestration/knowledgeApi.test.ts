/** How a knowledge entry's scope reads in the release, the knowledge base and the entry's panel. */
import { describe, expect, it } from 'vitest'
import { scopeText } from './knowledgeApi'

const scope = (over: Record<string, string>): Record<string, string> => ({
  family: '',
  material: '',
  process: '',
  region: '',
  period: '',
  ...over
})

describe('the scope of a knowledge entry', () => {
  it('says an entry without a family reaches every family, also when it names a process', () => {
    expect(scopeText(scope({}))).toBe('every family')
    expect(scopeText(scope({ process: 'packaging' }))).toBe('every family · process packaging')
  })

  it('names the family first, then the other parts', () => {
    expect(scopeText(scope({ family: 'Liquid soap', region: 'DE' }))).toBe('Liquid soap · region DE')
  })
})
