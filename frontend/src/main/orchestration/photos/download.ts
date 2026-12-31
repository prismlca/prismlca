/**
 * One product photo from its server: a plain https GET that carries nothing but the program's name and version — no
 * cookie, no referrer, no id. It stops at the size limit while the answer is still coming, whatever length the server
 * announced, and after a fixed time in all, so a server that sends a byte a minute holds nothing up. A redirect is
 * followed by hand, each step checked like the first address (address.ts); a step to a server the person did not
 * agree to ends it, with that server's name.
 */
import type { IncomingMessage } from 'node:http'
import { get as httpsGet, type RequestOptions } from 'node:https'

import { checkAddress, PhotoError, publicLookup } from './address'

export const MAX_DOWNLOAD = 8 * 1024 * 1024
export const TIMEOUT_MS = 20_000
const MAX_REDIRECTS = 3

export type Get = (
  options: RequestOptions,
  answer: (res: IncomingMessage) => void
) => {
  on: (event: 'error', fn: (e: Error) => void) => unknown
}

export interface DownloadOptions {
  hosts: ReadonlySet<string>
  /** The program's version, the only thing said about this installation. */
  version: string
  signal: AbortSignal
  /** For tests. */
  get?: Get
  timeoutMs?: number
}

type Answer = { data: Buffer } | { redirect: string }

const words = (e: Error, timeout: AbortSignal): Error => {
  if (e instanceof PhotoError) return e
  if (timeout.aborted) return new PhotoError('The server took too long.')
  const code = (e as NodeJS.ErrnoException).code
  return new PhotoError(`The server could not be reached${code ? ` (${code})` : ''}.`)
}

function ask(url: URL, o: DownloadOptions, signal: AbortSignal): Promise<Answer> {
  return new Promise((resolve, reject) => {
    const request = (o.get ?? httpsGet)(
      {
        protocol: 'https:',
        hostname: url.hostname,
        path: `${url.pathname}${url.search}`,
        agent: false,
        rejectUnauthorized: true,
        lookup: publicLookup(),
        signal,
        headers: {
          Accept: 'image/jpeg,image/png,image/webp',
          'Accept-Encoding': 'identity',
          'User-Agent': `PrismLCA/${o.version}`
        }
      },
      (res) => {
        const refuse = (why: string): void => {
          reject(new PhotoError(why))
          res.destroy()
        }
        res.on('error', reject)
        // An answer cut off before its end closes without 'end'; after a settled promise this says nothing.
        res.on('close', () => reject(new PhotoError('The answer broke off.')))
        const status = res.statusCode ?? 0
        if (status >= 300 && status < 400 && res.headers.location) {
          resolve({ redirect: res.headers.location })
          return void res.destroy()
        }
        if (status !== 200) return refuse(`The server answered ${status}.`)
        if ((res.headers['content-encoding'] ?? 'identity') !== 'identity')
          return refuse('The server sent the picture packed, so it is not opened.')
        const tooLarge = `The picture is larger than ${MAX_DOWNLOAD / 1024 / 1024} MB.`
        if (Number(res.headers['content-length']) > MAX_DOWNLOAD) return refuse(tooLarge)
        const parts: Buffer[] = []
        let size = 0
        res.on('data', (part: Buffer) => {
          size += part.length
          if (size > MAX_DOWNLOAD) return refuse(tooLarge)
          parts.push(part)
        })
        res.on('end', () => {
          if (res.complete) resolve({ data: Buffer.concat(parts) })
        })
      }
    )
    request.on('error', reject)
  })
}

/** The bytes the server sent for this address. Rejects with a PhotoError in words for the person. */
export async function download(address: string, o: DownloadOptions): Promise<Buffer> {
  const timeout = AbortSignal.timeout(o.timeoutMs ?? TIMEOUT_MS)
  const signal = AbortSignal.any([o.signal, timeout])
  let url = checkAddress(address, o.hosts)
  for (let step = 0; step <= MAX_REDIRECTS; step++) {
    let answer: Answer
    try {
      answer = await ask(url, o, signal)
    } catch (e) {
      throw words(e as Error, timeout)
    }
    if ('data' in answer) return answer.data
    let next: string
    try {
      next = new URL(answer.redirect, url).href
    } catch {
      throw new PhotoError('The server sent the request on to something that is no address.')
    }
    try {
      url = checkAddress(next, o.hosts)
    } catch (e) {
      throw new PhotoError(`The server sent the request on: ${(e as Error).message}`)
    }
  }
  throw new PhotoError('The server sent the request on too often.')
}
