/** The content of a stored model as tables: each process with its inputs, outputs and emissions, and the parameters. */
import { resultText } from './reviewApi'
import type { StoredExchange, StoredModel, StoredProcess } from './versionsApi'

const TYPE: Record<string, string> = {
  production: 'Output',
  substitution: 'Avoided',
  technosphere: 'Input',
  biosphere: 'Elementary flow'
}

const nameOf = (e: { name: string | null; product: string | null }): string =>
  e.name && e.product && e.product !== e.name
    ? `${e.name} (${e.product})`
    : (e.name ?? e.product ?? 'not on record')

function from(e: StoredExchange, model: string): string {
  if (e.type === 'biosphere') return e.categories.join(', ')
  return [e.location, e.database ?? model].filter(Boolean).join(' · ')
}

function Process({ p, model, open }: { p: StoredProcess; model: string; open: boolean }): JSX.Element {
  return (
    <details className="orch-version-process" open={open}>
      <summary>
        {nameOf(p)} <span className="hint-sm">{[p.location, p.unit].filter(Boolean).join(' · ')}</span>
      </summary>
      {p.comment ? <p className="hint-sm">{p.comment}</p> : null}
      <table className="orch-table" aria-label={`Exchanges of ${p.name ?? p.code}`}>
        <thead>
          <tr>
            <th>Kind</th>
            <th>Name</th>
            <th>Amount</th>
            <th>From</th>
            <th>Comment</th>
          </tr>
        </thead>
        <tbody>
          {p.exchanges.map((e, i) => (
            <tr key={i}>
              <td>{TYPE[e.type] ?? e.type}</td>
              <td className="orch-version-wrap">{nameOf(e)}</td>
              <td className="orch-num">
                {resultText(e.amount)} {e.unit ?? ''}
                {e.formula ? <div className="hint-sm">= {e.formula}</div> : null}
              </td>
              <td className="orch-version-wrap">{from(e, model)}</td>
              <td className="orch-version-wrap">{e.comment ?? ''}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </details>
  )
}

export default function VersionModel({
  content,
  onOpenCopy
}: {
  content: StoredModel
  onOpenCopy: () => void
}): JSX.Element {
  return (
    <section className="orch-board-section" aria-label="Model as it was">
      <div className="orch-version-actions">
        <h4>Model · {content.model}</h4>
        <span className="spacer" />
        <button className="btn sm" title="Make a new model with this content" onClick={onOpenCopy}>
          Open as a copy
        </button>
      </div>
      {content.research ? (
        <p className="hint-sm">
          Its research log is kept too: {content.research.toLocaleString('en')}{' '}
          {content.research === 1 ? 'entry' : 'entries'}.
        </p>
      ) : null}
      {content.processes.map((p, i) => (
        <Process key={p.code} p={p} model={content.model} open={i === 0} />
      ))}
      {content.linked.map((l) => (
        <div key={l.database}>
          <h5>From {l.database}, as it was then</h5>
          {l.processes.map((p) => (
            <Process key={p.code} p={p} model={l.database} open={false} />
          ))}
        </div>
      ))}
      {content.parameters.length ? (
        <>
          <h5>Parameters</h5>
          <table className="orch-table compact" aria-label="Parameters as they were">
            <thead>
              <tr>
                <th>Name</th>
                <th>Value</th>
                <th>Formula</th>
                <th>Description</th>
              </tr>
            </thead>
            <tbody>
              {content.parameters.map((p) => (
                <tr key={p.name}>
                  <td>{p.name}</td>
                  <td className="orch-num">
                    {resultText(p.amount)} {p.unit ?? ''}
                  </td>
                  <td>{p.formula ?? ''}</td>
                  <td className="orch-version-wrap">{p.description ?? ''}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      ) : null}
    </section>
  )
}
