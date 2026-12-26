/**
 * The pilots of a run about to start, to change by hand: per family the products built first, each to swap for
 * another product of the family or to take out, and one more to add. What is shown is what the run would do: every
 * change is planned anew by the backend before the run can be started. Closed until a person opens it, since the
 * suggested pilots are right for most runs.
 */
import { useMemo, useState } from 'react'

import UnitCombo from '../../components/UnitCombo'
import type { ChoosableFamily, PilotChoice, RunPreview } from '../../../../shared/orchestration'
import { quantityText } from './api'
import { canRemove, choose, matching, pilotsOf } from './pilotChoice'

/** Families shown at once; the search finds the others. */
const SHOWN = 40
/** From this many families on, there is a search. */
const SEARCH_FROM = 6

interface Props {
  preview: RunPreview
  choice: PilotChoice[]
  /** The change is being planned: nothing else can be changed until it is. */
  busy: boolean
  onChoose: (choice: PilotChoice[]) => void
}

export default function PilotChooser({ preview, choice, busy, onChoose }: Props): JSX.Element | null {
  const families = useMemo(() => preview.families ?? [], [preview.families])
  const [open, setOpen] = useState(false)
  const [find, setFind] = useState('')
  const found = useMemo(() => matching(families, find), [families, find])
  if (!families.length) return null
  if (!open)
    return (
      <button className="link-btn" onClick={() => setOpen(true)}>
        Choose the pilots yourself
      </button>
    )
  return (
    <section className="orch-choose" role="group" aria-label="Pilots of this run">
      <p className="hint-sm">
        The products of a family are built from its pilots. Your choice holds for this run only.
      </p>
      {families.length >= SEARCH_FROM ? (
        <input
          className="orch-input wide"
          type="search"
          aria-label="Find a family or product"
          placeholder="Find a family or product"
          value={find}
          onChange={(e) => setFind(e.target.value)}
        />
      ) : null}
      <div className="orch-choose-list">
        {found.slice(0, SHOWN).map((f) => (
          <Family
            key={f.family}
            family={f}
            ids={pilotsOf(preview, f.family)}
            max={preview.maxPilots ?? 1}
            changed={choice.some((c) => c.family === f.family)}
            busy={busy}
            onChange={(ids) => onChoose(choose(choice, f, ids))}
          />
        ))}
        {found.length > SHOWN ? (
          <p className="hint-sm">{found.length - SHOWN} more families: use the search to find one.</p>
        ) : null}
        {found.length ? null : <p className="hint-sm">No family or product matches.</p>}
      </div>
    </section>
  )
}

function Family(p: {
  family: ChoosableFamily
  ids: string[]
  max: number
  changed: boolean
  busy: boolean
  onChange: (ids: string[]) => void
}): JSX.Element {
  // The place being filled: a pilot's position, or the one after the last to add one.
  const [slot, setSlot] = useState<number | null>(null)
  const { family, ids } = p
  const byId = new Map(family.products.map((x) => [x.id, x]))
  const name = (id: string): string => byId.get(id)?.name ?? byId.get(id)?.key ?? 'A product'
  const detail = (id: string): string =>
    [byId.get(id)?.key, quantityText(byId.get(id)?.size)].filter(Boolean).join(' · ')
  const free = family.products.map((x) => x.id).filter((id) => !ids.includes(id))
  const picker = (at: number): JSX.Element => (
    <Picker
      label={at < ids.length ? `Product instead of ${name(ids[at])}` : `Another pilot of ${family.family}`}
      ids={free}
      name={name}
      detail={detail}
      onClose={() => setSlot(null)}
      onPick={(id) => {
        setSlot(null)
        p.onChange(at < ids.length ? ids.map((x, i) => (i === at ? id : x)) : [...ids, id])
      }}
    />
  )
  return (
    <div className="orch-choose-family" role="group" aria-label={`Pilots of ${family.family}`}>
      <div className="orch-choose-head">
        <b>{family.family}</b>
        <span className="muted">{family.products.length} products</span>
        {p.changed ? (
          <button
            className="link-btn"
            aria-label={`Back to the suggestion for ${family.family}`}
            disabled={p.busy}
            onClick={() => p.onChange(family.suggested)}
          >
            Back to the suggestion
          </button>
        ) : null}
      </div>
      {ids.length ? (
        <ol>
          {ids.map((id, i) => (
            <li key={id}>
              <div className="orch-choose-pilot">
                <span>
                  {name(id)} <span className="muted">{detail(id)}</span>
                </span>
                <button
                  className="link-btn"
                  aria-label={`Swap ${name(id)}`}
                  disabled={p.busy || !free.length}
                  onClick={() => setSlot(i)}
                >
                  Swap
                </button>
                {canRemove(family, ids) ? (
                  <button
                    className="link-btn"
                    aria-label={`Take out ${name(id)}`}
                    disabled={p.busy}
                    onClick={() => p.onChange(ids.filter((x) => x !== id))}
                  >
                    Take out
                  </button>
                ) : null}
              </div>
              {slot === i ? picker(i) : null}
            </li>
          ))}
        </ol>
      ) : (
        <p className="hint-sm">No pilot: its products are all built at once.</p>
      )}
      {slot === ids.length ? (
        picker(ids.length)
      ) : ids.length < p.max && free.length ? (
        <button
          className="link-btn"
          aria-label={`Add a pilot to ${family.family}`}
          disabled={p.busy}
          onClick={() => setSlot(ids.length)}
        >
          Add a pilot
        </button>
      ) : null}
    </div>
  )
}

function Picker(p: {
  label: string
  ids: string[]
  name: (id: string) => string
  detail: (id: string) => string
  onPick: (id: string) => void
  onClose: () => void
}): JSX.Element {
  const [text, setText] = useState('')
  return (
    <UnitCombo
      autoFocus
      ariaLabel={p.label}
      placeholder="Type a name or key"
      value={text}
      units={p.ids}
      label={p.name}
      describe={p.detail}
      max={50}
      onChange={setText}
      onPick={p.onPick}
      onCommit={p.onClose}
    />
  )
}
