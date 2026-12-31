/**
 * Which families a knowledge entry concerns, as a model sorted it, and the person's word above that: a family left out
 * is not shown the entry and its models are not checked against it, so every one can be put back here, or left out.
 */
import { useState } from 'react'

import {
  knowledgeApi,
  type EntryFamilies as Families,
  type FamilyStanding,
  type KnowledgeDetail
} from './knowledgeApi'

const ORDER: FamilyStanding['stands'][] = ['home', 'yes', 'unsure', 'open', 'no']
const LABEL: Record<FamilyStanding['stands'], string> = {
  home: 'written here',
  yes: 'concerned',
  unsure: 'unsure, counts as concerned',
  open: 'not sorted yet, counts as concerned',
  no: 'left out'
}

export default function EntryFamilies({
  entry,
  onChanged,
  onError
}: {
  entry: KnowledgeDetail
  onChanged: (families: Families) => void
  onError: (message: string) => void
}): JSX.Element | null {
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const { list, fixed } = entry.families
  if (fixed || list.length < 2) return null

  const count = (...stands: FamilyStanding['stands'][]): number =>
    list.filter((f) => stands.includes(f.stands)).length
  const unsettled = count('unsure', 'open')
  const reason = list.find((f) => f.by === 'ai' && f.reason)?.reason

  const decide = (family: string, concerns: boolean): void => {
    setBusy(true)
    knowledgeApi
      .decideFamilies(entry.id, entry.version, [family], concerns)
      .then(onChanged)
      .catch((e: unknown) => onError(e instanceof Error ? e.message : String(e)))
      .finally(() => setBusy(false))
  }

  return (
    <section aria-label="Families it concerns">
      <h5>Families it concerns</h5>
      <p className="hint-sm">
        {count('home', 'yes')} of {list.length}
        {unsettled ? `, ${unsettled} not settled` : ''}
        {reason ? `. The model that sorted it: ${reason}` : '.'}{' '}
        <button className="link-btn" aria-expanded={open} onClick={() => setOpen(!open)}>
          {open ? 'Hide the families' : 'Show the families'}
        </button>
      </p>
      {open ? (
        <ul className="orch-knowledge-models" aria-label="Families">
          {[...list]
            .sort((a, b) => ORDER.indexOf(a.stands) - ORDER.indexOf(b.stands))
            .map((f) => (
              <li key={f.family}>
                {f.family}{' '}
                <span className="hint-sm">
                  {LABEL[f.stands]}
                  {f.by === 'person' ? ', your choice' : ''}
                </span>{' '}
                {entry.state === 'active' && f.stands !== 'home' ? (
                  <button
                    className="link-btn"
                    disabled={busy}
                    aria-label={`${f.stands === 'no' ? 'Include' : 'Leave out'} ${f.family}`}
                    onClick={() => decide(f.family, f.stands === 'no')}
                  >
                    {f.stands === 'no' ? 'Include' : 'Leave out'}
                  </button>
                ) : null}
              </li>
            ))}
        </ul>
      ) : null}
    </section>
  )
}
