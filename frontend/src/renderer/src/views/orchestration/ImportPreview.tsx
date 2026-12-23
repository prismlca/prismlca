/**
 * What an import would change, before it does: new products, changed ones with each change, products
 * that came back, products missing from this delivery, and the rows that cannot be imported. Products
 * that did not change are only counted.
 */
import type { FieldChange, Preview } from './api'
import OtherContents from './OtherContents'

function show(v: unknown): string {
  if (v === null || v === undefined || v === '') return '—'
  if (Array.isArray(v)) return v.join(' › ')
  if (typeof v === 'object' && v && 'value' in v) {
    const q = v as { value: number; unit: string }
    return `${Number(q.value.toPrecision(6))} ${q.unit}`
  }
  return String(v)
}

function changeText(c: FieldChange): string {
  const field =
    c.field === 'category_hints'
      ? 'category'
      : c.field.startsWith('unread.')
        ? `${c.field.slice(7)} (not read)`
        : c.field.replace(/^extra\./, '')
  return `${field}: ${show(c.before)} → ${show(c.after)}`
}

function Section({
  title,
  count,
  shown,
  children,
  open
}: {
  title: string
  count: number
  shown: number
  children: JSX.Element[]
  open?: boolean
}): JSX.Element | null {
  if (!count) return null
  return (
    <details className="orch-preview-sec" open={open}>
      <summary>
        {title} <b>{count}</b>
      </summary>
      <ul>{children}</ul>
      {count > shown ? <p className="hint-sm">The first {shown} are listed.</p> : null}
    </details>
  )
}

export default function ImportPreview({ preview }: { preview: Preview }): JSX.Element {
  const s = preview.stats
  return (
    <div className="orch-preview">
      <p className="orch-preview-sum" role="status">
        {s.rows} rows read: <b>{s.new}</b> new, <b>{s.changed}</b> changed, <b>{s.unchanged}</b> unchanged
        {s.missing ? (
          <>
            , <b>{s.missing}</b> missing from this delivery
          </>
        ) : null}
        {s.invalid ? (
          <>
            , <b className="bad">{s.invalid}</b> cannot be imported
          </>
        ) : null}
        .
      </p>
      {preview.counted?.length ? <OtherContents counted={preview.counted} /> : null}
      {s.sales ? (
        <p className="hint-sm" aria-label="Sales figures">
          Sales figures updated for {s.sales.toLocaleString('en')} {s.sales === 1 ? 'product' : 'products'}.
          That changes no product and no model.
        </p>
      ) : null}
      {preview.private?.length ? (
        <p className="hint-sm" aria-label="Private columns">
          Private, no AI sees {preview.private.length === 1 ? 'it' : 'them'}: {preview.private.join(', ')}.
        </p>
      ) : null}
      {preview.withdrawn?.length ? (
        <p className="hint-sm" aria-label="No longer product data">
          Taken out of the product data, earlier deliveries included: {preview.withdrawn.join(', ')}. Models
          and knowledge entries keep what AI workers wrote from it, and their old chats still hold it:
          continuing one sends it again.
        </p>
      ) : null}
      {preview.kept_families ? (
        <p className="hint-sm" aria-label="Families kept">
          {preview.kept_families === 1
            ? 'One product gets a new name or category and keeps its family.'
            : `${preview.kept_families.toLocaleString('en')} products get a new name or category and keep their family.`}{' '}
          If one is another kind of product now, change its family after the import: “New name or category” on
          the Products tab lists them.
        </p>
      ) : null}
      <Section title="Cannot be imported" count={s.invalid} shown={preview.invalid.length} open>
        {preview.invalid.map((i) => (
          <li key={`i${i.row}`}>
            Row {i.row}
            {i.key ? ` (${i.key})` : ''}: {i.reasons.join('; ')}
          </li>
        ))}
      </Section>
      <Section title="Changed" count={s.changed} shown={preview.changed.length} open={s.changed <= 20}>
        {preview.changed.map((c) => (
          <li key={c.product_id}>
            <b>{c.name ?? c.key}</b> <span className="orch-from">{c.key}</span>
            {c.reappeared ? <span className="orch-chip">back again</span> : null}
            {c.changes.map((x) => (
              <div key={x.field} className="hint-sm">
                {changeText(x)}
              </div>
            ))}
            {c.kept_family ? <div className="hint-sm">keeps its family: {c.kept_family}</div> : null}
          </li>
        ))}
      </Section>
      <Section title="New" count={s.new} shown={preview.new.length}>
        {preview.new.map((n) => (
          <li key={`n${n.row}`}>
            {n.name ?? n.key} <span className="orch-from">{n.key}</span>
          </li>
        ))}
      </Section>
      <Section
        title="Back again, unchanged"
        count={preview.reappeared.length}
        shown={preview.reappeared.length}
      >
        {preview.reappeared.map((r) => (
          <li key={r.product_id}>
            {r.name ?? r.key} <span className="orch-from">{r.key}</span>
          </li>
        ))}
      </Section>
      <Section title="Missing from this delivery" count={s.missing} shown={preview.missing.length}>
        {preview.missing.map((m) => (
          <li key={m.product_id}>
            {m.name ?? m.key} <span className="orch-from">{m.key}</span>
          </li>
        ))}
      </Section>
      <Section title="Warnings" count={s.warnings} shown={preview.warnings.length}>
        {preview.warnings.map((w, i) => (
          <li key={`w${i}`}>
            Row {w.row}
            {w.key ? ` (${w.key})` : ''}: {w.message}
          </li>
        ))}
      </Section>
      {s.missing ? (
        <p className="hint-sm">
          Missing products are kept and marked; nothing is deleted. A product that comes back in a later
          delivery is recognised again.
        </p>
      ) : null}
    </div>
  )
}
