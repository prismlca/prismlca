/**
 * What a check against newer knowledge does not ask about: the entries sorted out for the families of models that have
 * not seen them. Listed so that nothing is dropped unseen, each with a button that has those models checked after all.
 */
import { useEffect, useState } from 'react'

import { knowledgeApi, type KeptBack } from './knowledgeApi'

export default function KeptBackEntries({
  portfolioId,
  version,
  disabled,
  onIncluded,
  onError
}: {
  portfolioId: string
  /** Changes with every dry run. */
  version: unknown
  disabled: boolean
  /** An entry was put back: the dry run is to be done again. */
  onIncluded: () => void
  onError: (message: string) => void
}): JSX.Element | null {
  const [kept, setKept] = useState<KeptBack[]>([])
  useEffect(() => {
    let current = true
    knowledgeApi
      .keptBack(portfolioId)
      .then((entries) => current && setKept(entries))
      .catch(() => undefined)
    return () => {
      current = false
    }
  }, [portfolioId, version])
  if (!kept.length) return null

  const include = (e: KeptBack): void =>
    void knowledgeApi
      .decideFamilies(e.id, e.version, e.families, true)
      .then(onIncluded)
      .catch((err: unknown) => onError(err instanceof Error ? err.message : String(err)))

  return (
    <details className="orch-wo-kept">
      <summary>
        {kept.length === 1 ? '1 entry is' : `${kept.length} entries are`} not checked in some models: sorted
        out for their families
      </summary>
      <ul className="orch-wo-ops" aria-label="Entries not checked">
        {kept.map((e) => (
          <li key={e.id}>
            {e.id} (v{e.version}) {e.topic}
            <span className="hint-sm">
              {' '}
              not for {e.families.join(', ')} · {e.models === 1 ? '1 model' : `${e.models} models`}
            </span>{' '}
            <button
              className="link-btn"
              disabled={disabled}
              aria-label={`Check ${e.id} in these families after all`}
              onClick={() => include(e)}
            >
              Check after all
            </button>
          </li>
        ))}
      </ul>
    </details>
  )
}
