/**
 * A work order's filter: the text, written by hand or proposed from a sentence, and what it selects as you
 * type — how many products match, how many it cannot decide and why, and the first matches by name. A
 * product whose data does not say whether the filter holds is never selected; the preview says so.
 */
import { useEffect, useState } from 'react'

import { workOrderApi, type SelectionPreview } from './workOrderApi'

const SHOWN = 8

interface Props {
  portfolioId: string
  /** What "Propose a filter" adds to its label: the model and about what it costs (estimateText.ts). */
  estimate?: string
  value: string
  onChange: (text: string) => void
  disabled?: boolean
}

export default function FilterEditor({
  portfolioId,
  estimate,
  value,
  onChange,
  disabled
}: Props): JSX.Element {
  const [preview, setPreview] = useState<SelectionPreview | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [words, setWords] = useState('')
  const [asking, setAsking] = useState(false)
  const [note, setNote] = useState<string | null>(null)
  /** Bumped to ask again while models are left uncompared: a preview compares what fits in a moment. */
  const [round, setRound] = useState(0)
  useEffect(() => setRound(0), [portfolioId, value])

  useEffect(() => {
    // Nothing written yet is no mistake: the hint under the field says how a filter looks.
    if (!value.trim()) {
      setPreview(null)
      setError(null)
      return
    }
    let live = true
    const timer = setTimeout(
      () => {
        workOrderApi
          .preview(portfolioId, value)
          .then((p) => {
            if (!live) return
            setPreview(p)
            setError(null)
            if (p.index?.unchecked) setRound((n) => n + 1)
          })
          .catch((e: unknown) => live && setError(e instanceof Error ? e.message : String(e)))
      },
      round ? 100 : 400
    )
    return () => {
      live = false
      clearTimeout(timer)
    }
  }, [portfolioId, value, round])

  const suggest = (): void => {
    setAsking(true)
    setNote(null)
    void window.prism.orchestration
      .suggestFilter(portfolioId, words)
      .then((s) => {
        if ('filter' in s) {
          onChange(s.filter)
          setNote(s.note ?? null)
        } else setNote('none' in s ? `No filter proposed: ${s.none}` : s.error)
      })
      .finally(() => setAsking(false))
  }

  return (
    <section className="orch-wo-section" aria-label="Which products">
      <h4>Which products</h4>
      <div className="orch-wo-suggest">
        <input
          className="orch-input wide"
          aria-label="Describe the products in words"
          placeholder="Describe the products in words, e.g. all shampoos above half a litre"
          value={words}
          disabled={disabled || asking}
          onChange={(e) => setWords(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && words.trim() && suggest()}
        />
        <button className="btn sm" disabled={disabled || asking || !words.trim()} onClick={suggest}>
          {asking ? 'Proposing…' : `Propose a filter${estimate ?? ''}`}
        </button>
      </div>
      <textarea
        className="orch-input wide orch-wo-code"
        aria-label="Filter"
        rows={2}
        spellCheck={false}
        placeholder='family = "Shampoo" and product.volume >= 500 ml — empty selects every product'
        value={value}
        disabled={disabled}
        onChange={(e) => onChange(e.target.value)}
      />
      {note ? <p className="hint-sm">{note}</p> : null}
      {error ? (
        <p className="orch-wo-error" role="alert">
          {error}
        </p>
      ) : preview ? (
        <div className="orch-wo-preview" aria-label="What the filter selects">
          <span>
            <b>{preview.counts.match}</b> match · {preview.counts.no} do not ·{' '}
            {preview.counts.unknown ? (
              <b>{preview.counts.unknown} cannot be decided</b>
            ) : (
              '0 cannot be decided'
            )}
          </span>
          {preview.index?.unchecked ? (
            <span className="hint-sm" role="status">
              Comparing models with their current state: {preview.index.unchecked.toLocaleString('en')} still
              to go, so these counts may move. The dry run compares every model.
            </span>
          ) : null}
          {preview.matches.length ? (
            <span className="hint-sm">
              {preview.matches
                .slice(0, SHOWN)
                .map((m) => m.name ?? m.id)
                .join(', ')}
              {preview.counts.match > SHOWN ? ', …' : ''}
            </span>
          ) : null}
          {preview.unknown.slice(0, 5).map((u) => (
            <span key={u.id} className="hint-sm">
              {u.label ?? u.id}: {u.reasons.join('; ')}
            </span>
          ))}
        </div>
      ) : null}
    </section>
  )
}
