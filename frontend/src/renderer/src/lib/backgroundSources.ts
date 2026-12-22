/**
 * The workspaces a new one can take its background data from (GET /setup/background/sources), and what has
 * been chosen of them; and the start of the copy. Used by the New workspace dialog and by the setup gate.
 */
import { useEffect, useState } from 'react'
import type { ImportStatus } from '../components/ImportProgress'
import { api } from './api'

export interface BackgroundSourceInfo {
  workspace: string
  databases: { name: string; label: string; activities: number; indexed: boolean }[]
  /** What the copy takes on disk at most; less when the workspace holds large models or not all is chosen. */
  max_bytes: number
}

export interface BackgroundChoice {
  workspace: string
  databases: string[]
}

/** Read afresh whenever a view that offers them opens. Without an answer nothing is offered: creating an
 *  empty workspace and importing into it do not depend on this. */
export function useBackgroundSources(): BackgroundSourceInfo[] {
  const [sources, setSources] = useState<BackgroundSourceInfo[]>([])
  useEffect(() => {
    let gone = false
    api<BackgroundSourceInfo[]>('GET', '/api/v1/setup/background/sources')
      .then((found) => {
        if (!gone) setSources(found)
      })
      .catch(() => {})
    return () => {
      gone = true
    }
  }, [])
  return sources
}

/** Fill the active, empty workspace. Answers with the started job. Where the answer got lost but the job did
 *  start, the job's status is the answer: otherwise nobody would follow it. */
export async function startBackgroundCopy(copy: BackgroundChoice): Promise<ImportStatus> {
  const asked = Date.now() / 1000
  try {
    return await api<ImportStatus>('POST', '/api/v1/setup/background/copy', copy)
  } catch (refused) {
    const st = await api<ImportStatus>('GET', '/api/v1/setup/status').catch(() => null)
    if (st?.copied_from === copy.workspace && (st.started_at ?? 0) >= asked) return st
    throw refused
  }
}

/** A workspace chosen with all it offers. */
export function wholeSource(source: BackgroundSourceInfo): BackgroundChoice {
  return { workspace: source.workspace, databases: source.databases.map((d) => d.name) }
}
