/**
 * Opening a model of a saved version as a model of its own: the mode hands over the stored model, the core writes it
 * (engine/model_from_archive.py). Both requests name the workspace that was active on the click, so a switch in
 * between is refused instead of putting the copy in the other one.
 */
import { ipcMain } from 'electron'

import { WORKSPACE_UNKNOWN, activeWorkspace, pinnedTo } from '../ai/workspacePin'
import type { AiIpcDeps } from '../ipc/shared'
import { getSettings } from '../settings'
import type { CopyRequest, OpenedCopy } from '../../shared/orchestration'
import { call, modelFromArchive } from './coreCalls'
import { OFF } from './runs'

const enc = encodeURIComponent

async function openCopy(raw: AiIpcDeps['apiRequest'], r: CopyRequest): Promise<OpenedCopy> {
  const home = await activeWorkspace(raw)
  if (!home) return { error: WORKSPACE_UNKNOWN }
  const api = pinnedTo(home, raw)
  const stored = await call<{ archive: string }>(
    api,
    'GET',
    `/api/v1/orchestration/versions/${enc(r.versionId)}/products/${enc(r.productId)}/model`
  )
  return { database: (await modelFromArchive(api, stored.archive, r.name, r.birth)).database }
}

export function registerVersionIpc(deps: AiIpcDeps): void {
  ipcMain.handle('orchestration:version:open-copy', async (_e, r: CopyRequest): Promise<OpenedCopy> => {
    if (!getSettings().orchestrationEnabled) return { error: OFF }
    try {
      return await openCopy(deps.apiRequest, r)
    } catch (e) {
      return { error: e instanceof Error ? e.message : String(e) }
    }
  })
}
