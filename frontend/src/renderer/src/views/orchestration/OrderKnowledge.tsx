/**
 * What a work order's workers changed in the shared knowledge base: a correction holds for every product the entry
 * concerns, also those the order does not cover, so the order says which it made and how many models outside it are
 * affected. Each entry opens on the Knowledge tab.
 */
import type { OrderKnowledgeChange } from './workOrderApi'

function reach(c: OrderKnowledgeChange): string {
  if (!c.corrected || !c.outside) return ''
  return c.outside === 1
    ? ' · 1 model outside this work order was built on the earlier version'
    : ` · ${c.outside.toLocaleString('en')} models outside this work order were built on the earlier version`
}

export default function OrderKnowledge({
  changes,
  onOpen
}: {
  changes: OrderKnowledgeChange[]
  onOpen: (id: string) => void
}): JSX.Element | null {
  if (!changes.length) return null
  return (
    <section className="orch-wo-section" aria-label="Shared knowledge changed">
      <h4>Shared knowledge changed</h4>
      <p className="hint-sm">
        The AI workers of this work order wrote or corrected these entries. They hold for other products too.
      </p>
      <ul className="orch-wo-ops">
        {changes.map((c) => (
          <li key={`${c.id}-${c.version}`}>
            <button
              className="link-btn"
              aria-label={`Open knowledge entry ${c.id}`}
              onClick={() => onOpen(c.id)}
            >
              {c.id}
            </button>{' '}
            {c.corrected ? `corrected to v${c.version}` : 'new'}: {c.topic}
            <span className="hint-sm">
              {reach(c)}
              {c.current ? '' : ' · changed again since'}
            </span>
            {c.reason ? <div className="hint-sm">{c.reason}</div> : null}
          </li>
        ))}
      </ul>
    </section>
  )
}
