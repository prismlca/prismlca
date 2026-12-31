import { describe, expect, it, vi } from 'vitest'

import { PhotoError } from './address'
import { fetchPhotos, GIVE_UP_AFTER, type PhotoRunDeps } from './photoRun'

const PNG = Buffer.concat([
  Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0, 0, 0, 13]),
  Buffer.from('IHDR'),
  Buffer.from([0, 0, 0, 9, 0, 0, 0, 9]),
  Buffer.alloc(20)
])

function setUp(
  photos: [string, string][],
  over: Partial<PhotoRunDeps> = {},
  storeStatus = 200
): { calls: [string, string, unknown][]; deps: PhotoRunDeps } {
  const calls: [string, string, unknown][] = []
  const waiting = photos.map(([id, host]) => ({ id, host, url: `https://${host}/${id}` }))
  return {
    calls,
    deps: {
      api: (async (method: string, path: string, body?: unknown) => {
        if (method === 'GET') return { status: 200, body: { waiting } }
        calls.push([method, path.split('/orchestration')[1], body])
        return { status: storeStatus, body: { error: { message: 'A batch run works in this workspace.' } } }
      }) as PhotoRunDeps['api'],
      version: '1',
      toJpeg: async () => Buffer.from('jpeg'),
      onProgress: () => {},
      fetchPhoto: async () => PNG,
      ...over
    }
  }
}
const live = (): AbortSignal => new AbortController().signal

describe('fetchPhotos', () => {
  it('asks only the servers agreed to and stores what was encoded here', async () => {
    const { calls, deps } = setUp([
      ['p1', 'a.example'],
      ['p2', 'b.example']
    ])
    const r = await fetchPhotos('pf', ['a.example'], live(), deps)
    expect(r).toMatchObject({ total: 1, saved: 1, failed: 0 })
    expect(calls).toHaveLength(1)
    expect(calls[0]).toMatchObject([
      'PUT',
      '/photos/p1',
      { data_b64: Buffer.from('jpeg').toString('base64'), source_type: 'image/png' }
    ])
  })

  it('never decodes what is no picture, and says why it was not kept', async () => {
    const toJpeg = vi.fn()
    const { calls, deps } = setUp([['p1', 'a.example']], {
      toJpeg,
      fetchPhoto: async () => Buffer.from('<svg/>'.padEnd(80))
    })
    expect(await fetchPhotos('pf', ['a.example'], live(), deps)).toMatchObject({ saved: 0, failed: 1 })
    expect(toJpeg).not.toHaveBeenCalled()
    expect(calls[0]).toEqual([
      'POST',
      '/photos/p1/failed',
      { reason: 'The file is no JPEG, PNG or still WebP picture.' }
    ])
  })

  it('leaves a server alone that keeps failing, and goes on with the others', async () => {
    const many = Array.from({ length: 40 }, (_, i): [string, string] => [`p${i}`, 'down.example'])
    const { calls, deps } = setUp([...many, ['ok', 'a.example']], {
      fetchPhoto: async (url) => {
        if (url.includes('down')) throw new PhotoError('The server answered 503.')
        return PNG
      }
    })
    const r = await fetchPhotos('pf', ['down.example', 'a.example'], live(), deps)
    expect(r.saved).toBe(1)
    expect(r.failed).toBeLessThan(GIVE_UP_AFTER + 4)
    expect(r.error).toContain('down.example failed 5 times in a row')
    expect(calls.filter(([m]) => m === 'PUT')).toHaveLength(1)
  })

  it('stops where it is and marks no photo failed for it', async () => {
    const stop = new AbortController()
    const { calls, deps } = setUp(
      Array.from({ length: 9 }, (_, i): [string, string] => [`p${i}`, 'a.example']),
      {
        fetchPhoto: async () => {
          stop.abort()
          throw new Error('aborted')
        }
      }
    )
    expect((await fetchPhotos('pf', ['a.example'], stop.signal, deps)).error).toMatch(/^Stopped/)
    expect(calls).toEqual([])
  })

  it('asks for no further photo once the backend refuses to store them', async () => {
    const photos = Array.from({ length: 30 }, (_, i): [string, string] => [`p${i}`, 'a.example'])
    const { calls, deps } = setUp(photos, {}, 409)
    const r = await fetchPhotos('pf', ['a.example'], live(), deps)
    expect(r.error).toBe('A batch run works in this workspace.')
    expect(calls.length).toBeLessThanOrEqual(4)
  })
})
