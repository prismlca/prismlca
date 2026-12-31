import { createServer, get as httpGet, type RequestListener, type Server } from 'node:http'
import type { AddressInfo } from 'node:net'
import { afterEach, describe, expect, it } from 'vitest'

import { download, MAX_DOWNLOAD, type DownloadOptions, type Get } from './download'

let server: Server | null = null
afterEach(() => {
  server?.closeAllConnections()
  server?.close()
  server = null
})

/** Asks a server on this computer with the very request the download makes; only where it goes differs. */
async function fetchFrom(answer: RequestListener, over: Partial<DownloadOptions> = {}): Promise<Buffer> {
  server = createServer(answer)
  await new Promise<void>((ok) => server!.listen(0, '127.0.0.1', ok))
  const { port } = server.address() as AddressInfo
  const get: Get = (o, done) =>
    httpGet({ ...o, protocol: 'http:', hostname: '127.0.0.1', port, lookup: undefined }, done)
  return download('https://cdn.example.com/a?w=1', {
    hosts: new Set(['cdn.example.com']),
    version: '1.2.3',
    signal: new AbortController().signal,
    get,
    ...over
  })
}

describe('download', () => {
  it('says the version and nothing else about this installation', async () => {
    let seen: Record<string, unknown> = {}
    const data = await fetchFrom((req, res) => {
      seen = { url: req.url, ...req.headers }
      res.end('picture')
    })
    expect(data.toString()).toBe('picture')
    expect(seen['url']).toBe('/a?w=1')
    expect(seen['user-agent']).toBe('PrismLCA/1.2.3')
    expect(Object.keys(seen).sort()).toEqual([
      'accept',
      'accept-encoding',
      'connection',
      'host',
      'url',
      'user-agent'
    ])
  })

  it('stops at the size limit though the server announced no length', async () => {
    let sent = 0
    const endless: RequestListener = (_req, res) => {
      const more = (): void => {
        while (!res.destroyed && res.write(Buffer.alloc(256 * 1024))) sent += 256 * 1024
        if (!res.destroyed) res.once('drain', more)
      }
      more()
    }
    await expect(fetchFrom(endless)).rejects.toThrow('larger than 8 MB')
    expect(sent).toBeLessThan(MAX_DOWNLOAD * 4)
  })

  it('believes an announced length that is too large, and asks for nothing more', async () => {
    const big: RequestListener = (_req, res) => {
      res.setHeader('content-length', String(MAX_DOWNLOAD + 1))
      res.write('x')
    }
    await expect(fetchFrom(big)).rejects.toThrow('larger than 8 MB')
  })

  it('gives up on a server that keeps dripping', async () => {
    const drip: RequestListener = (_req, res) => {
      const t = setInterval(() => res.write('x'), 20)
      res.on('close', () => clearInterval(t))
    }
    await expect(fetchFrom(drip, { timeoutMs: 150 })).rejects.toThrow('took too long')
  })

  it.each([
    ['an error', (_q, r) => r.writeHead(404).end(), 'The server answered 404.'],
    ['a packed answer', (_q, r) => r.writeHead(200, { 'content-encoding': 'gzip' }).end('x'), 'packed'],
    [
      'an answer that breaks off',
      (_q, r) => {
        r.writeHead(200, { 'content-length': '100' })
        r.write('x', () => r.destroy())
      },
      /broke off|could not be reached/
    ]
  ] as [string, RequestListener, string | RegExp][])('refuses %s', async (_what, answer, why) => {
    await expect(fetchFrom(answer)).rejects.toThrow(why)
  })

  it('follows a redirect on the same server, checked like the first address', async () => {
    const data = await fetchFrom((req, res) =>
      req.url === '/b' ? res.end('there') : res.writeHead(302, { location: '/b' }).end()
    )
    expect(data.toString()).toBe('there')
  })

  it.each([
    ['another server', 'https://tracker.example/x', 'tracker.example is not one of the servers'],
    ['this computer', 'https://127.0.0.1/x', 'names no server by name'],
    ['plain http', 'http://cdn.example.com/x', 'Only https'],
    ['a file', 'file:///etc/passwd', 'Only https'],
    ['itself for ever', '/again', 'too often']
  ])('follows none to %s', async (_what, location, why) => {
    await expect(fetchFrom((_q, res) => res.writeHead(302, { location }).end())).rejects.toThrow(why)
  })

  it('does not reach a name that leads into the private network', async () => {
    const own = download('https://localhost/a', {
      hosts: new Set(['localhost']),
      version: '1',
      signal: new AbortController().signal
    })
    await expect(own).rejects.toThrow('leads into a private network')
  })
})
