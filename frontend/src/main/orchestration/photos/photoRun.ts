/**
 * Fetching a portfolio's product photos, on a click that names the servers they come from.
 *
 * The backend says which photos wait (orchestration/photos.py); only those on a server the person agreed to are
 * asked for. Each is downloaded (download.ts), recognised by its content (pictureHeader.ts), decoded in the sandbox and
 * encoded anew (decoder.ts), and handed to the backend, which keeps it for good. A photo that fails says why and can
 * be tried again; a server that fails several times in a row is left alone, and its other photos stay waiting.
 */
import { createHash } from 'node:crypto'

import type { PhotoFetchProgress, PhotoFetchResult } from '../../../shared/orchestration'
import type { Transport } from '../coreCalls'
import { PhotoError } from './address'
import { download } from './download'
import { pictureHeader, type PictureType } from './pictureHeader'

const AT_ONCE = 4
/** Failures of one server in a row after which its remaining photos are not asked for. */
export const GIVE_UP_AFTER = 5

export interface PhotoRunDeps {
  api: Transport
  version: string
  toJpeg: (data: Buffer, type: PictureType) => Promise<Buffer>
  onProgress: (p: PhotoFetchProgress) => void
  /** For tests. */
  fetchPhoto?: typeof download
}

interface Waiting {
  id: string
  url: string
  host: string
}

const BASE = '/api/v1/orchestration'

const messageOf = (r: { status: number; body: unknown }): string =>
  (r.body as { error?: { message?: string } } | null)?.error?.message ??
  `The photo could not be stored (HTTP ${r.status}).`

export async function fetchPhotos(
  portfolioId: string,
  agreed: readonly string[],
  signal: AbortSignal,
  d: PhotoRunDeps
): Promise<PhotoFetchResult> {
  const progress: PhotoFetchProgress = { portfolioId, done: 0, total: 0, saved: 0, failed: 0 }
  const hosts = new Set(agreed)
  const listed = await d.api('GET', `${BASE}/portfolios/${encodeURIComponent(portfolioId)}/photos`)
  if (listed.status >= 400) return { ...progress, error: messageOf(listed) }
  const queue = ((listed.body as { waiting?: Waiting[] }).waiting ?? []).filter((w) => hosts.has(w.host))
  progress.total = queue.length
  const inARow = new Map<string, number>()
  const leftAlone = new Set<string>()
  // The backend refused to store: a batch run holds the workspace, the disk is full. No further photo is asked for.
  let refused: string | undefined

  const one = async (w: Waiting): Promise<void> => {
    const path = `${BASE}/photos/${encodeURIComponent(w.id)}`
    let stored: { status: number; body: unknown }
    try {
      const data = await (d.fetchPhoto ?? download)(w.url, { hosts, version: d.version, signal })
      const { type } = pictureHeader(data)
      const jpeg = await d.toJpeg(data, type)
      if (signal.aborted) return
      stored = await d.api('PUT', path, {
        data_b64: jpeg.toString('base64'),
        source_sha256: createHash('sha256').update(data).digest('hex'),
        source_type: type
      })
      if (stored.status < 400) {
        progress.saved += 1
        inARow.set(w.host, 0)
      }
    } catch (e) {
      // Stopped on the way: that says nothing about the photo.
      if (signal.aborted) return
      const reason = e instanceof PhotoError ? e.message : 'The photo could not be fetched.'
      stored = await d.api('POST', `${path}/failed`, { reason })
      progress.failed += 1
      const n = (inARow.get(w.host) ?? 0) + 1
      inARow.set(w.host, n)
      if (n >= GIVE_UP_AFTER) leftAlone.add(w.host)
    }
    if (stored.status >= 400) refused ??= messageOf(stored)
    progress.done += 1
    d.onProgress({ ...progress })
  }

  const worker = async (): Promise<void> => {
    for (let w = queue.shift(); w && !signal.aborted && !refused; w = queue.shift())
      if (!leftAlone.has(w.host)) await one(w)
  }
  await Promise.all(Array.from({ length: AT_ONCE }, worker))
  if (refused) return { ...progress, error: refused }
  if (signal.aborted)
    return { ...progress, error: 'Stopped. The photos saved so far stay; the others wait for the next time.' }
  if (leftAlone.size)
    return {
      ...progress,
      error: `${[...leftAlone].join(', ')} failed ${GIVE_UP_AFTER} times in a row, so its other photos were not asked for.`
    }
  return progress
}
