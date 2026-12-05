/**
 * The column mapping to confirm: for each column of the list, the product field it feeds (with its unit
 * or category level), and below the table the fields that identify a product from one delivery to the
 * next.
 */
import {
  EXTRA_FIELD,
  IGNORE_FIELD,
  MASS_UNITS,
  MAX_CATEGORY_LEVELS,
  PRODUCT_FIELDS,
  VOLUME_UNITS,
  type MappingColumnSpec
} from '../../../../shared/orchestration'
import type { ColumnInfo, Mapping } from './api'

const KIND = new Map<string, string>(PRODUCT_FIELDS.map((f) => [f.id, f.kind]))
const LABEL = new Map<string, string>(PRODUCT_FIELDS.map((f) => [f.id, f.label]))

const WHY: Record<string, string> = {
  previous: 'as last time',
  data: 'from the values',
  header: 'from the header',
  model: 'proposed by the model'
}

/** The key parts a mapping can offer: every mapped single field, and every column kept as extra. */
export function keyOptions(mapping: Mapping): { id: string; label: string }[] {
  const out: { id: string; label: string }[] = []
  for (const [label, spec] of Object.entries(mapping.columns)) {
    if (spec.field === EXTRA_FIELD) out.push({ id: `extra.${label}`, label: `${label} (extra)` })
    else if (spec.field !== IGNORE_FIELD && spec.field !== 'category')
      out.push({ id: spec.field, label: LABEL.get(spec.field) ?? spec.field })
  }
  return out
}

interface Props {
  columns: ColumnInfo[]
  mapping: Mapping
  why: Record<string, string>
  onChange: (m: Mapping) => void
}

export default function MappingTable({ columns, mapping, why, onChange }: Props): JSX.Element {
  const setColumn = (label: string, spec: MappingColumnSpec): void => {
    const next = { ...mapping, columns: { ...mapping.columns, [label]: spec } }
    const valid = new Set(keyOptions(next).map((k) => k.id))
    onChange({ ...next, key: next.key.filter((k) => valid.has(k)) })
  }
  const taken = new Map<string, string>()
  for (const [label, spec] of Object.entries(mapping.columns))
    if (KIND.has(spec.field) && spec.field !== 'category') taken.set(spec.field, label)

  const options = keyOptions(mapping)
  return (
    <>
      <div className="orch-table-wrap orch-mapping-wrap">
        <table className="orch-table orch-mapping" aria-label="Column mapping">
          <thead>
            <tr>
              <th>Column</th>
              <th>Values</th>
              <th>Field</th>
              <th>Unit or level</th>
            </tr>
          </thead>
          <tbody>
            {columns.map((c) => {
              const spec = mapping.columns[c.key] ?? { field: EXTRA_FIELD }
              const kind = KIND.get(spec.field)
              return (
                <tr key={c.key}>
                  <td className="orch-name">
                    {c.key}
                    {why[c.key] && why[c.key] !== 'none' ? (
                      <span className="orch-from">{WHY[why[c.key]] ?? why[c.key]}</span>
                    ) : null}
                  </td>
                  <td className="orch-examples" title={c.examples.join(' · ')}>
                    {c.examples.slice(0, 3).join(' · ') || <i>empty</i>}
                  </td>
                  <td>
                    <select
                      className="orch-select"
                      aria-label={`Field for ${c.key}`}
                      value={spec.field}
                      onChange={(e) => {
                        const field = e.target.value
                        setColumn(c.key, field === 'category' ? { field, level: 1 } : { field })
                      }}
                    >
                      {PRODUCT_FIELDS.map((f) => (
                        <option
                          key={f.id}
                          value={f.id}
                          disabled={f.kind !== 'category' && taken.has(f.id) && taken.get(f.id) !== c.key}
                        >
                          {f.label}
                        </option>
                      ))}
                      <option value={EXTRA_FIELD}>Keep as extra field</option>
                      <option value={IGNORE_FIELD}>Leave out</option>
                    </select>
                  </td>
                  <td>
                    {kind === 'mass' || kind === 'volume' ? (
                      <select
                        className="orch-select"
                        aria-label={`Unit for ${c.key}`}
                        value={spec.unit ?? ''}
                        onChange={(e) =>
                          setColumn(c.key, { field: spec.field, unit: e.target.value || undefined })
                        }
                      >
                        <option value="">from the values</option>
                        {(kind === 'mass' ? MASS_UNITS : VOLUME_UNITS).map((u) => (
                          <option key={u} value={u}>
                            {u}
                          </option>
                        ))}
                      </select>
                    ) : kind === 'category' ? (
                      <select
                        className="orch-select"
                        aria-label={`Category level for ${c.key}`}
                        value={spec.level ?? 1}
                        onChange={(e) =>
                          setColumn(c.key, { field: 'category', level: Number(e.target.value) })
                        }
                      >
                        {Array.from({ length: MAX_CATEGORY_LEVELS }, (_, i) => (
                          <option key={i + 1} value={i + 1}>
                            Level {i + 1}
                          </option>
                        ))}
                      </select>
                    ) : null}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
      <fieldset className="orch-key-pick">
        <legend>Identify a product by</legend>
        {options.length ? (
          options.map((o) => (
            <label key={o.id} className="orch-toggle">
              <input
                type="checkbox"
                checked={mapping.key.includes(o.id)}
                onChange={(e) =>
                  onChange({
                    ...mapping,
                    key: e.target.checked ? [...mapping.key, o.id] : mapping.key.filter((k) => k !== o.id)
                  })
                }
              />
              {o.label}
            </label>
          ))
        ) : (
          <span className="hint-sm">Map a column first.</span>
        )}
        <p className="hint-sm">
          The same key in the next delivery is the same product. An article number or GTIN is best; without
          one, name, brand and size together.
        </p>
      </fieldset>
    </>
  )
}
