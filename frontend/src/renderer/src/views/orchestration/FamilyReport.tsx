/**
 * Products whose workers said they belong to another family, asked once for all of them: the family they come
 * from, the one the workers named, each worker's reason, and the answer — move them (to the family named, or to
 * one a person picks or types) or keep them where they are. Their models were deleted when they reported; they
 * are built again in the family they have after the answer.
 */
import { useState } from 'react'

import { orch } from './api'
import type { DecisionGroup } from './reviewApi'

interface Props {
  group: DecisionGroup
  portfolioId: string
  busy?: boolean
  onMove: (groupId: string, family: string) => void
  onKeep: (groupId: string) => void
}

export default function FamilyReport({ group: g, portfolioId, busy, onMove, onKeep }: Props): JSX.Element {
  const report = g.report!
  const [other, setOther] = useState('')
  const [families, setFamilies] = useState<string[] | null>(null)
  const n = g.product_count ?? g.products.length
  const name = (id: string): string => {
    const p = g.products.find((x) => x.id === id)
    return p ? (p.name ?? p.key) : id
  }
  const listFamilies = (): void => {
    if (families) return
    void orch
      .families(portfolioId)
      .then((r) => setFamilies(r.families.map((f) => f.name).filter((f) => f !== report.from)))
      .catch(() => setFamilies([]))
  }
  const listId = `families-${g.group_id}`
  return (
    <li className="orch-decision" role="group" aria-label={`Family report ${g.group_id}`}>
      <div className="orch-decision-head">
        <b>{g.group_id}</b> {g.question}
        <span className="hint-sm">
          {' '}
          ·{' '}
          {n === 1
            ? `1 product from “${report.from}” waits; its model was deleted, and it is built again in the family you choose`
            : `${n.toLocaleString('en')} products from “${report.from}” wait; their models were deleted, and they are built again in the family you choose`}
        </span>
      </div>
      <ul className="hint-sm orch-report-reasons">
        {report.reasons.map((r) => (
          <li key={r.product_id}>
            <b>{name(r.product_id)}</b>: {r.reason}
          </li>
        ))}
      </ul>
      {n > g.products.length ? (
        <div className="hint-sm">and {(n - g.products.length).toLocaleString('en')} more</div>
      ) : null}
      <div className="orch-decision-foot">
        {report.to ? (
          <button
            className="btn sm primary"
            aria-label={`Move ${g.group_id} to ${report.to}`}
            disabled={busy}
            onClick={() => onMove(g.group_id, report.to!)}
          >
            Move to “{report.to}”
          </button>
        ) : null}
        <input
          className="orch-input"
          aria-label={`Other family for ${g.group_id}`}
          placeholder="Another family, or a new one"
          list={listId}
          value={other}
          maxLength={200}
          onFocus={listFamilies}
          onChange={(e) => setOther(e.target.value)}
        />
        <datalist id={listId}>
          {(families ?? []).map((f) => (
            <option key={f} value={f} />
          ))}
        </datalist>
        <button
          className="btn sm"
          aria-label={`Move ${g.group_id} to the other family`}
          disabled={busy || !other.trim()}
          onClick={() => onMove(g.group_id, other.trim())}
        >
          Move there
        </button>
        <span className="spacer" />
        <button
          className="btn sm"
          aria-label={`Keep ${g.group_id} in ${report.from}`}
          disabled={busy}
          onClick={() => onKeep(g.group_id)}
        >
          Keep in “{report.from}”
        </button>
      </div>
    </li>
  )
}
