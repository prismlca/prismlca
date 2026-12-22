/**
 * Copying background data into the empty workspace the gate stands in front of: the offer, the progress of a
 * running copy, and what is left to say when one failed or was cancelled. `children` are the gate's other
 * ways in, `picker` its workspace switcher; while a copy runs there is nothing to choose and no other
 * workspace can be opened, so both give way to its progress.
 */
import { type ReactNode, useEffect, useState } from 'react'
import { api } from '../lib/api'
import { errMsg } from '../lib/errors'
import {
  type BackgroundChoice,
  startBackgroundCopy,
  useBackgroundSources,
  wholeSource
} from '../lib/backgroundSources'
import ImportProgress, { type ImportStatus } from '../components/ImportProgress'
import { useImportJob } from '../views/useImportJob'
import BackgroundCopyFields from './BackgroundCopyFields'

/** Brightway's own throwaway workspace: the import wizard proposes another name before it fills it. */
const BRIGHTWAY_DEFAULT = 'default'

export default function GateCopy({
  project,
  started,
  onCopied,
  picker,
  children
}: {
  project: string
  /** The copy the New workspace dialog has started for this workspace. */
  started: ImportStatus | null
  onCopied: () => void
  picker: ReactNode
  children: ReactNode
}): JSX.Element {
  const sources = useBackgroundSources()
  const [picked, setPicked] = useState<BackgroundChoice | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [starting, setStarting] = useState(false)
  // An import running here belongs to its wizard, which shows it and says when it is done.
  const ours = (st: ImportStatus | null): boolean => !!st?.copied_from && st.project === project
  const { status, trouble, follow } = useImportJob((st) => {
    if (ours(st) && st.state === 'done') onCopied()
  })
  useEffect(() => {
    if (started) follow(started)
  }, [started, follow])

  const choice = picked ?? (sources.length ? wholeSource(sources[0]) : null)
  const start = async (): Promise<void> => {
    if (!choice || starting) return
    setStarting(true)
    setError(null)
    try {
      follow(await startBackgroundCopy(choice))
    } catch (e) {
      setError(errMsg(e))
    } finally {
      setStarting(false)
    }
  }

  const shown = ours(status) ? status : null
  if (shown && (shown.state === 'running' || shown.state === 'done'))
    return (
      <>
        <h3>Copying background data</h3>
        <p className="hint">
          From workspace <b>{shown.copied_from}</b> into <b>{project}</b>. It opens as soon as everything is
          there.
        </p>
        <ImportProgress
          status={shown}
          trouble={trouble}
          onCancel={async () => {
            await api('POST', '/api/v1/setup/cancel')
          }}
        />
      </>
    )
  return (
    <>
      {children}
      {shown ? <ImportProgress status={shown} trouble={trouble} /> : null}
      {choice && project !== BRIGHTWAY_DEFAULT ? (
        <div className="gate-choice gate-copy" role="group" aria-label="Copy from another workspace">
          <div className="gate-choice-h">
            <b>Already in another workspace</b>
          </div>
          <div>
            <BackgroundCopyFields sources={sources} value={choice} onChange={setPicked} />
          </div>
          <button
            className="btn"
            onClick={() => void start()}
            disabled={starting || !choice.databases.length}
          >
            Copy background data
          </button>
          {error ? (
            <p className="modal-err" role="alert">
              {error}
            </p>
          ) : null}
        </div>
      ) : null}
      {picker}
    </>
  )
}
