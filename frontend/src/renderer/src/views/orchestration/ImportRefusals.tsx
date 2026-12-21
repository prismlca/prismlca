import type { SupplierImport } from './api'

/** After an import: the supplier values it did not take, each with its row and reason. The sheet stays on this list
 *  until it is closed, so a value the import refused is never lost without a word. */
export default function ImportRefusals({ supplier }: { supplier: SupplierImport }): JSX.Element {
  const shown = supplier.skipped_rows.length
  return (
    <div className="orch-preview">
      <p className="orch-preview-sum" role="status">
        The products are imported, but <b className="bad">{supplier.skipped}</b> supplier{' '}
        {supplier.skipped === 1 ? 'value was' : 'values were'} not taken
        {supplier.written ? ` (${supplier.written} taken)` : ''}. Correct them in the list and import it
        again, or enter them in the product panel.
      </p>
      <details className="orch-preview-sec" open>
        <summary>
          Supplier values not taken <b>{supplier.skipped}</b>
        </summary>
        <ul>
          {supplier.skipped_rows.map((r) => (
            <li key={`${r.row}-${r.key}`}>
              Row {r.row}
              {r.key ? ` (${r.key})` : ''}: {r.why}
            </li>
          ))}
        </ul>
        {supplier.skipped > shown ? <p className="hint-sm">The first {shown} are listed.</p> : null}
      </details>
    </div>
  )
}
