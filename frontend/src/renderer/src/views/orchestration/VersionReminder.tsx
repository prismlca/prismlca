/**
 * One line where models are about to be brought up to date: before an import and before a work order starts. Shown only
 * while the portfolio has finished models and one of them changed since the last version; it never stops anything.
 */
import { useEffect, useState } from 'react'

import SaveVersion from './SaveVersion'
import { versionsApi, type VersionList } from './versionsApi'

export default function VersionReminder({ portfolioId }: { portfolioId: string }): JSX.Element | null {
  const [list, setList] = useState<VersionList | null>(null)
  const [saving, setSaving] = useState(false)
  const [saved, setSaved] = useState<string | null>(null)

  useEffect(() => {
    let live = true
    versionsApi
      .list(portfolioId)
      .then((l) => live && setList(l))
      .catch(() => undefined) // a reminder that cannot be worked out is left away
    return () => {
      live = false
    }
  }, [portfolioId])

  if (saved)
    return (
      <p className="hint-sm" role="status">
        {saved}
      </p>
    )
  if (!list?.models || !list.changed) return null
  const last = list.versions[0]
  return (
    <div className="hint-sm orch-version-reminder" role="note" aria-label="Version reminder">
      {last
        ? `Models changed since the last version, “${last.name}”.`
        : 'No version of this portfolio is saved yet.'}{' '}
      To look at today’s models later, save them first.{' '}
      <button className="btn sm" onClick={() => setSaving(true)}>
        Save version …
      </button>
      {saving ? (
        <SaveVersion
          portfolioId={portfolioId}
          list={list}
          onClose={() => setSaving(false)}
          onSaved={(_v, notice) => {
            setSaving(false)
            setSaved(notice)
          }}
        />
      ) : null}
    </div>
  )
}
