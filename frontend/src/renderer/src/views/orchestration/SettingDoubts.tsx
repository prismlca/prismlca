/**
 * What the pilots' reviewers doubted about the run's settings, once for the run, above the families of the
 * pilots' release. A reviewer inside a batch run writes its doubts about the settings themselves in one line,
 * each doubt tagged with the setting it doubts, and that line stands in every model; the backend groups the
 * pilots' lines by the tag (orchestration/setting_doubts.py). One row per setting says in how many pilots it
 * was doubted and opens to the reviewers' words, pilot by pilot. Doubts tied to no setting, and the pilots
 * whose review could not be read, are listed apart: an unread review never counts as one without doubts.
 *
 * It only shows. The run builds its followers under the settings it started with; a person who changes the
 * profile now is asked how to go on when releasing (useGoOn.ts).
 */
import { useState } from 'react'

import type { SettingDoubtsSummary } from '../../../../shared/orchestration'

const WHY: Record<string, string> = {
  no_review: 'no review on record',
  cut_off: 'review cut off',
  too_long: 'review too long to read in full',
  unreadable: 'review without tagged findings',
  empty_line: 'its run-settings line names no doubt'
}

const plural = (n: number, one: string, many: string): string => `${n} ${n === 1 ? one : many}`

function Group(p: {
  name: string
  label: string
  count: string
  open: boolean
  onToggle: () => void
  children: JSX.Element
}): JSX.Element {
  return (
    <li className={`orch-doubt${p.open ? ' open' : ''}`}>
      <button
        className="orch-fam-toggle orch-doubt-head"
        aria-expanded={p.open}
        aria-label={p.label}
        onClick={p.onToggle}
      >
        <span className="orch-caret" aria-hidden="true">
          ▸
        </span>
        <span className="orch-fam-name">{p.name}</span>
        <span className="orch-doubt-count">{p.count}</span>
      </button>
      {p.open ? p.children : null}
    </li>
  )
}

export default function SettingDoubts({ doubts: d }: { doubts: SettingDoubtsSummary }): JSX.Element | null {
  const [open, setOpen] = useState<Record<string, boolean>>({})
  if (!d.pilots || (!d.settings.length && !d.untagged.length && !d.unread.length)) {
    return d.read ? (
      <p className="orch-card-hint" role="status" aria-label="Doubts about the run settings">
        No reviewer of the {plural(d.read, 'pilot', 'pilots')} doubted the run settings.
      </p>
    ) : null
  }
  const toggle = (key: string): void => setOpen({ ...open, [key]: !open[key] })
  const of = d.read ? ` of ${d.read}` : ''
  return (
    <div className="orch-doubts" role="region" aria-label="Doubts about the run settings">
      <h5>
        The reviewers’ doubts about the run settings{' '}
        <span className="orch-muted">
          · {d.read} of {plural(d.pilots, 'pilot’s review', 'pilots’ reviews')} read
        </span>
      </h5>
      <p className="hint-sm">
        Each reviewer names its doubts about the settings themselves in one line, tagged with the setting;
        here they are counted per setting. The run builds its followers under the settings it started with.
      </p>
      {d.read && !d.settings.length && !d.untagged.length ? (
        <p className="hint-sm">No reviewer whose review was read doubted the run settings.</p>
      ) : null}
      <ul className="orch-doubt-list">
        {d.settings.map((s) => (
          <Group
            key={s.name}
            name={s.name}
            label={`Doubts about ${s.name}`}
            count={`doubted in ${s.pilots.length}${of} pilot${d.read === 1 ? '' : 's'}`}
            open={!!open[s.name]}
            onToggle={() => toggle(s.name)}
          >
            <ul className="orch-doubt-words">
              {s.pilots.flatMap((p) =>
                p.doubts.map((x, i) => (
                  <li key={`${p.task_id}-${i}`}>
                    <span className="orch-doubt-pilot">{p.product ?? 'Pilot'}</span> {x.text}
                    {x.also.length ? (
                      <span className="orch-muted"> (also under {x.also.join(', ')})</span>
                    ) : null}
                  </li>
                ))
              )}
            </ul>
          </Group>
        ))}
        {d.untagged.length ? (
          <Group
            name="Tied to no setting"
            label="Doubts tied to no setting"
            count={`in ${d.untagged.length}${of} pilot${d.read === 1 ? '' : 's'}`}
            open={!!open['']}
            onToggle={() => toggle('')}
          >
            <ul className="orch-doubt-words">
              {d.untagged.flatMap((p) =>
                p.doubts.map((text, i) => (
                  <li key={`${p.task_id}-${i}`}>
                    <span className="orch-doubt-pilot">{p.product ?? 'Pilot'}</span> {text}
                  </li>
                ))
              )}
            </ul>
          </Group>
        ) : null}
      </ul>
      {d.unread.length ? (
        <p className="hint-sm" aria-label="Pilots whose review was not read">
          Not read: {d.unread.map((u) => `${u.product ?? 'Pilot'} (${WHY[u.why] ?? u.why})`).join('; ')}.
        </p>
      ) : null}
    </div>
  )
}
