import { describe, expect, it } from 'vitest'

import { stubForPartText } from './attachments'
import { compactMessages } from './contextBudget'
import { dropPhotos, photoParts } from './productPhoto'
import type { ChatMessage } from './providers/types'

const PHOTO = { data_b64: '/9j/', current: true }

describe('photoParts', () => {
  it('hands a model that sees the picture, and one that does not a line', () => {
    const [picture, text] = photoParts(PHOTO, { vision: true })
    expect(picture).toEqual({ type: 'image_url', image_url: { url: 'data:image/jpeg;base64,/9j/' } })
    expect(text.text).not.toContain('earlier delivery')
    expect(photoParts({ ...PHOTO, current: false }, { vision: true })[1].text).toContain('earlier delivery')
    const blind = photoParts(PHOTO, { vision: false })
    expect(blind).toHaveLength(1)
    expect(blind[0].type).toBe('text')
    expect(photoParts(undefined, { vision: true })).toEqual([])
  })

  it('takes a photo out again once photos are switched off, and no other picture', () => {
    const attached = { type: 'image_url', image_url: { url: 'data:image/png;base64,AA' } }
    const messages = [
      {
        role: 'user',
        content: [{ type: 'text', text: 'briefing' }, ...photoParts(PHOTO, { vision: true }), attached]
      },
      { role: 'user', content: 'and now?' }
    ] as ChatMessage[]
    dropPhotos(messages)
    const once = JSON.stringify(messages)
    expect(once).not.toContain('/9j/')
    expect(once).toContain('briefing')
    expect(once).toContain('Product photos were switched off')
    expect(messages[0].content).toContainEqual(attached)
    dropPhotos(messages)
    expect(JSON.stringify(messages)).toBe(once)
  })

  it('puts the copied product’s photo beside the own one, and takes both out together', () => {
    const both = photoParts({ ...PHOTO, copiedFrom: 'COPY' }, { vision: true })
    expect(both.map((p) => p.type)).toEqual(['image_url', 'text', 'image_url', 'text'])
    expect(both[2]).toEqual({ type: 'image_url', image_url: { url: 'data:image/jpeg;base64,COPY' } })
    expect(both[3].text).toContain('not of yours')
    expect(photoParts({ ...PHOTO, copiedFrom: 'COPY' }, { vision: false })).toHaveLength(1)
    expect(stubForPartText(String(both[3].text))).toContain('set aside')
    const attached = { type: 'image_url', image_url: { url: 'data:image/png;base64,AA' } }
    const messages = [
      { role: 'user', content: [{ type: 'text', text: 'briefing' }, ...both, attached] }
    ] as ChatMessage[]
    dropPhotos(messages)
    const left = JSON.stringify(messages)
    expect(left).not.toMatch(/9j|COPY|copied model/)
    expect(messages[0].content).toHaveLength(3)
    expect(messages[0].content).toContainEqual(attached)
  })

  it('leaves the briefing standing when the context is compacted', () => {
    const briefing = '<product id="p1">cat food</product>'
    const messages = [
      { role: 'system', content: 's' },
      { role: 'user', content: [{ type: 'text', text: briefing }, ...photoParts(PHOTO, { vision: true })] },
      ...Array.from({ length: 6 }, (_, i) => [
        {
          role: 'assistant',
          content: null,
          tool_calls: [{ id: `c${i}`, type: 'function', function: { name: 'calculate', arguments: '{}' } }]
        },
        { role: 'tool', tool_call_id: `c${i}`, content: 'x' }
      ]).flat()
    ] as unknown as ChatMessage[]
    expect(compactMessages(messages, 2)).toBeGreaterThan(0)
    const kept = JSON.stringify(messages[1].content)
    expect(kept).toContain('cat food')
    expect(kept).toContain('product photo was set aside')
    expect(kept).not.toContain('image_url')
  })

  it('takes no other text for its caption', () => {
    expect(stubForPartText('What does the photo show?')).toBeNull()
  })
})
