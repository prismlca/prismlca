/**
 * The profile check on the Profile tab: one request to the review model that reads the settings and says
 * where they do not fit together — before a run, where a flaw in a setting would come back as the same
 * review finding in every model. The button names the model and what the request costs; the answer
 * stays on the page until the app closes, and says which revision it read and when that is no longer the
 * current one.
 */
import { useEffect, useState } from 'react'

import type { ProfileCheckEstimate, ProfileCheckResult } from '../../../../shared/orchestration'
import { estimateSuffix } from './estimateText'

/** The last answer per portfolio, so leaving the tab does not cost a second request. An answer names the
 *  workspace it was read in: a restored copy of a workspace holds a portfolio of the same id. */
const kept = new Map<string, ProfileCheckResult>()

/** " · model · about $x", as the mode's other paid buttons say it; nothing while the estimate is not there. */
export function costLabel(e: ProfileCheckEstimate | null): string {
  return !e || e.error ? '' : estimateSuffix(e.modelLabel, e.usd)
}

export default function ProfileCheck({
  portfolioId,
  rev
}: {
  portfolioId: string
  rev: number
}): JSX.Element {
  const [estimate, setEstimate] = useState<ProfileCheckEstimate | null>(null)
  const [result, setResult] = useState<ProfileCheckResult | null>(kept.get(portfolioId) ?? null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    let live = true
    setEstimate(null)
    setResult(kept.get(portfolioId) ?? null)
    void window.prism.orchestration.estimateProfileCheck(portfolioId).then((e) => live && setEstimate(e))
    return () => {
      live = false
    }
    // A new revision may have changed the review model, and with it the price.
  }, [portfolioId, rev])

  const check = async (): Promise<void> => {
    setBusy(true)
    try {
      const answer = await window.prism.orchestration.checkProfile(portfolioId)
      if (!answer.error) kept.set(portfolioId, answer)
      setResult(answer)
    } finally {
      setBusy(false)
    }
  }

  const none = rev === 0
  const current = estimate && !estimate.error ? estimate : null
  // An answer is shown only for the workspace on screen, which the estimate names once it is there.
  const answer = result && !result.error && current?.workspace === result.workspace ? result : null
  // The check read the profile and the rules: a new revision of either makes its answer one about the past.
  const stale = !!answer && (answer.rev !== rev || current?.rulesRev !== answer.rulesRev)
  return (
    <section className="orch-check" aria-label="Profile check">
      <h4>Before a run</h4>
      <p className="orch-check-hint">
        A setting holds for every product, so a flaw in one comes back in every model. The review model reads
        the settings above and the fixed rules once and says where they do not fit together.
      </p>
      <button
        className="btn sm"
        disabled={busy || none || !current}
        title={
          estimate?.error ??
          (none ? 'There is no revision to check yet.' : 'One request to the review model.')
        }
        onClick={() => void check()}
      >
        {busy ? 'Checking…' : `Check the settings${costLabel(estimate)}`}
      </button>
      {result?.error ? <div className="wb-error">{result.error}</div> : null}
      {answer ? (
        <div className="orch-check-result" role="status">
          <p className="orch-rev">
            {answer.modelLabel} read revision {answer.rev}
            {stale
              ? ' — the profile or the fixed rules have changed since; check again to see where they stand.'
              : '.'}
          </p>
          {answer.points.length ? (
            <ol className="orch-check-points">
              {answer.points.map((p) => (
                <li key={p.problem}>
                  {p.settings.length ? <strong>{p.settings.join(' · ')}</strong> : null}
                  <p>{p.problem}</p>
                  {p.waysOut.length ? (
                    <ul>
                      {p.waysOut.map((w) => (
                        <li key={w}>{w}</li>
                      ))}
                    </ul>
                  ) : null}
                </li>
              ))}
            </ol>
          ) : (
            <p>The review model found nothing in the settings that does not fit together.</p>
          )}
        </div>
      ) : null}
    </section>
  )
}
