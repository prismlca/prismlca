/**
 * The step before the AI proposes a column mapping: the person sees every column with its values and says which ones
 * the model gets. Nothing is sent until then; a column left unticked is not even named.
 */
import { useState } from 'react'

import type { ColumnInfo, Mapping } from './api'
import { extraFigures, staysHere, tickedAtFirst } from './confidentialColumns'

interface Props {
  columns: ColumnInfo[]
  mapping: Mapping
  busy: boolean
  onSend: (ticked: ReadonlySet<string>) => void
  onCancel: () => void
}

export default function SuggestColumns({ columns, mapping, busy, onSend, onCancel }: Props): JSX.Element {
  const [ticked, setTicked] = useState<ReadonlySet<string>>(() => new Set(tickedAtFirst(columns, mapping)))
  const figures = new Set(extraFigures(columns, mapping))
  const toggle = (key: string): void =>
    setTicked((cur) => {
      const next = new Set(cur)
      if (!next.delete(key)) next.add(key)
      return next
    })
  return (
    <section className="orch-suggest" aria-label="Columns the model gets">
      <p>
        The model gets the name and up to five values of each ticked column. Untick sales figures and anything
        else that must stay on this computer.
      </p>
      <div className="orch-table-wrap orch-mapping-wrap">
        <table className="orch-table orch-mapping">
          <thead>
            <tr>
              <th>Send</th>
              <th>Column</th>
              <th>Values</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {columns.map((c) => {
              const here = staysHere(mapping, c.key)
              return (
                <tr key={c.key}>
                  <td>
                    <input
                      type="checkbox"
                      aria-label={`Send ${c.key}`}
                      checked={!here && ticked.has(c.key)}
                      disabled={here || busy}
                      onChange={() => toggle(c.key)}
                    />
                  </td>
                  <td className="orch-name">{c.key}</td>
                  <td className="orch-examples" title={c.examples.join(' · ')}>
                    {c.examples.slice(0, 3).join(' · ') || <i>empty</i>}
                  </td>
                  <td className="hint-sm">
                    {here ? 'No AI sees it' : figures.has(c.key) ? 'Figures: could be sales' : ''}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
      <p className="hint-sm">
        An unticked column that feeds no field becomes Private: AI workers do not see it later either. You can
        change that in the mapping.
      </p>
      <div className="orch-import-row">
        <span className="spacer" />
        <button className="btn sm" disabled={busy} onClick={onCancel}>
          Back
        </button>
        <button className="btn sm primary" disabled={busy || !ticked.size} onClick={() => onSend(ticked)}>
          Send {ticked.size} {ticked.size === 1 ? 'column' : 'columns'}
        </button>
      </div>
    </section>
  )
}
