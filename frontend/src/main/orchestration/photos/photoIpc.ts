/**
 * The page's side of fetching product photos: start, stop, progress. Two switches have to be on — the mode's and
 * "Product photos from the web" (Settings → General → Experimental), which is off until somebody turns it on — and
 * every fetch is a click of its own that names the servers. Switching either off stops a fetch where it is.
 */
import { app, ipcMain } from 'electron'

import { pinnedToActiveWorkspace } from '../../ai/workspacePin'
import type { AiIpcDeps } from '../../ipc/shared'
import { getSettings } from '../../settings'
import type { PhotoFetchResult } from '../../../shared/orchestration'
import { OFF, track } from '../runs'
import { PhotoDecoder } from './decoder'
import { fetchPhotos } from './photoRun'
import { active } from './photoSwitch'

export const PHOTOS_OFF = 'Product photos from the web are switched off (Settings → General → Experimental).'

const allowed = (): string | null => {
  const s = getSettings()
  if (!s.orchestrationEnabled) return OFF
  return s.productPhotosEnabled ? null : PHOTOS_OFF
}

export function registerPhotoIpc(deps: AiIpcDeps): void {
  ipcMain.handle('orchestration:photos:stop', () => active.stop())

  ipcMain.handle(
    'orchestration:photos:fetch',
    async (_e, portfolioId: unknown, hosts: unknown): Promise<PhotoFetchResult> => {
      const id = String(portfolioId)
      const none = { portfolioId: id, done: 0, total: 0, saved: 0, failed: 0 }
      const off = allowed()
      if (off) return { ...none, error: off }
      if (active.running) return { ...none, error: 'Photos are being fetched already.' }
      const agreed = Array.isArray(hosts) ? hosts.filter((h): h is string => typeof h === 'string') : []
      const controller = new AbortController()
      const untrack = track(controller)
      const ended = active.start(controller)
      const decoder = new PhotoDecoder(deps.getWindow())
      try {
        return await fetchPhotos(id, agreed, controller.signal, {
          // Listed and stored in one workspace: after a switch the backend refuses, and the fetch ends.
          api: await pinnedToActiveWorkspace(deps.apiRequest),
          version: app.getVersion(),
          toJpeg: (data, type) => decoder.toJpeg(data, type),
          onProgress: (p) => deps.getWindow()?.webContents.send('orchestration:photos:progress', p)
        })
      } catch (e) {
        return { ...none, error: e instanceof Error ? e.message : String(e) }
      } finally {
        decoder.close()
        ended()
        untrack()
      }
    }
  )
}
