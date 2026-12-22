/**
 * The column mapping to confirm: for each column of the list, the product field it feeds (with its unit
 * or category level, for the one category column whose cells hold paths which end is the top level, and
 * for a quantity whose values read two ways its number format), and below the table the fields that
 * identify a product from one delivery to the next. A column can also carry a part of the product's supplier
 * value: kept apart for the scoring, never a field, never a key.
 */
import {
  AREA_UNITS,
  EXTRA_FIELD,
  IGNORE_FIELD,
  LENGTH_UNITS,
  MASS_UNITS,
  MAX_CATEGORY_LEVELS,
  PRODUCT_FIELDS,
  SUPPLIER_FIELDS,
  VOLUME_UNITS,
  isSupplierField,
  type MappingColumnSpec
} from '../../../../shared/orchestration'
import type { ColumnInfo, Mapping, NumberWhy } from './api'
import { categorySpec } from './categorySpec'
import { isQuantity, numberSpec, showsNumberPick } from './numberFormat'
import NumberFormatPick from './NumberFormatPick'

const KIND = new Map<string, string>(PRODUCT_FIELDS.map((f) => [f.id, f.kind]))
const LABEL = new Map<string, string>(PRODUCT_FIELDS.map((f) => [f.id, f.label]))

/** The units a measured field's column can name, by the field's kind. */
const MEASURED_UNITS: Record<string, readonly string[]> = {
  mass: MASS_UNITS,
  volume: VOLUME_UNITS,
  area: AREA_UNITS,
  length: LENGTH_UNITS
}

/** The longer reason, on hover, where the short one leaves something out. */
const WHY_MORE: Record<string, string> = {
  kinds:
    'Mapped as a count last time. Its values or its unit are lengths or areas, which are now read as such and compared per m or m².'
}

const WHY: Record<string, string> = {
  previous: 'as last time',
  kinds: 'was a count last time',
  data: 'from the values',
  header: 'from the header',
  model: 'proposed by the model'
}

/** The key parts a mapping can offer: every mapped single field, and every column kept as extra. */
export function keyOptions(mapping: Mapping): { id: string; label: string }[] {
  const out: { id: string; label: string }[] = []
  for (const [label, spec] of Object.entries(mapping.columns)) {
    if (spec.field === EXTRA_FIELD) out.push({ id: `extra.${label}`, label: `${label} (extra)` })
    else if (spec.field !== IGNORE_FIELD && spec.field !== 'category' && !isSupplierField(spec.field))
      out.push({ id: spec.field, label: LABEL.get(spec.field) ?? spec.field })
  }
  return out
}

interface Props {
  columns: ColumnInfo[]
  mapping: Mapping
  why: Record<string, string>
  numberWhy: Record<string, NumberWhy>
  /** The upload the mapping is for: a number format the person chooses is chosen for it. */
  uploadId: string
  onChange: (m: Mapping) => void
}

export default function MappingTable({
  columns,
  mapping,
  why,
  numberWhy,
  uploadId,
  onChange
}: Props): JSX.Element {
  const setColumn = (label: string, spec: MappingColumnSpec): void => {
    const next = { ...mapping, columns: { ...mapping.columns, [label]: spec } }
    const valid = new Set(keyOptions(next).map((k) => k.id))
    onChange({ ...next, key: next.key.filter((k) => valid.has(k)) })
  }
  const taken = new Map<string, string>()
  for (const [label, spec] of Object.entries(mapping.columns))
    if ((KIND.has(spec.field) && spec.field !== 'category') || isSupplierField(spec.field))
      taken.set(spec.field, label)
  // A path in one cell is split into levels only while a single column is the category (normalize.py).
  const oneCategory = Object.values(mapping.columns).filter((s) => s.field === 'category').length === 1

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
                      <span className="orch-from" title={WHY_MORE[why[c.key]]}>
                        {WHY[why[c.key]] ?? why[c.key]}
                      </span>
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
                        // A number format chosen stays with the column; a quantity without one takes the
                        // one its values show.
                        const numbers = isQuantity(field)
                          ? numberSpec(c, spec, numberWhy[c.key])
                          : numberSpec(undefined, spec, undefined)
                        setColumn(
                          c.key,
                          field === 'category' ? { ...categorySpec(c, 1), ...numbers } : { field, ...numbers }
                        )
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
                      <optgroup label="Supplier value (scoring only)">
                        {SUPPLIER_FIELDS.map((f) => (
                          <option
                            key={f.id}
                            value={f.id}
                            disabled={taken.has(f.id) && taken.get(f.id) !== c.key}
                          >
                            {f.label}
                          </option>
                        ))}
                      </optgroup>
                      <option value={EXTRA_FIELD}>Keep as extra field</option>
                      <option value={IGNORE_FIELD}>Leave out</option>
                    </select>
                  </td>
                  <td>
                    {kind && MEASURED_UNITS[kind] ? (
                      <select
                        className="orch-select"
                        aria-label={`Unit for ${c.key}`}
                        value={spec.unit ?? ''}
                        onChange={(e) => setColumn(c.key, { ...spec, unit: e.target.value || undefined })}
                      >
                        <option value="">from the values</option>
                        {MEASURED_UNITS[kind].map((u) => (
                          <option key={u} value={u}>
                            {u}
                          </option>
                        ))}
                      </select>
                    ) : kind === 'count' ? (
                      <input
                        className="orch-input orch-unit-input"
                        aria-label={`Unit for ${c.key}`}
                        placeholder="from the values"
                        title="What is counted, for values without a unit: Wl, St, rolls"
                        value={spec.unit ?? ''}
                        onChange={(e) =>
                          setColumn(c.key, {
                            ...spec,
                            unit: e.target.value.trim() ? e.target.value : undefined
                          })
                        }
                      />
                    ) : kind === 'content' ? (
                      <span className="hint-sm">Each value keeps its own unit</span>
                    ) : kind === 'category' ? (
                      <div className="orch-mapping-level">
                        <select
                          className="orch-select"
                          aria-label={`Category level for ${c.key}`}
                          value={spec.level ?? 1}
                          onChange={(e) => setColumn(c.key, { ...spec, level: Number(e.target.value) })}
                        >
                          {Array.from({ length: MAX_CATEGORY_LEVELS }, (_, i) => (
                            <option key={i + 1} value={i + 1}>
                              Level {i + 1}
                            </option>
                          ))}
                        </select>
                        {oneCategory && c.path_order ? (
                          <>
                            <select
                              className="orch-select"
                              aria-label={`Path order for ${c.key}`}
                              title="Which end of the path in each cell is the top level"
                              value={spec.path_order ?? 'root_first'}
                              onChange={(e) =>
                                setColumn(c.key, {
                                  field: 'category',
                                  level: spec.level ?? 1,
                                  ...(e.target.value === 'leaf_first' ? { path_order: 'leaf_first' } : {}),
                                  ...numberSpec(undefined, spec, undefined)
                                })
                              }
                            >
                              <option value="root_first">Top level first</option>
                              <option value="leaf_first">Top level last</option>
                            </select>
                            {c.path_example ? (
                              <span className="hint-sm">
                                Tree:{' '}
                                {(spec.path_order === 'leaf_first'
                                  ? [...c.path_example].reverse()
                                  : c.path_example
                                ).join(' › ')}
                              </span>
                            ) : null}
                            {c.path_order === 'leaf_first' && spec.path_order !== 'leaf_first' ? (
                              <span className="hint-sm">The values read top level last</span>
                            ) : null}
                          </>
                        ) : null}
                      </div>
                    ) : null}
                    {showsNumberPick(c, spec, numberWhy[c.key]) ? (
                      <NumberFormatPick
                        column={c}
                        spec={spec}
                        why={numberWhy[c.key]}
                        uploadId={uploadId}
                        columns={columns}
                        onChange={(next) => setColumn(c.key, next)}
                      />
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
