/**
 * The column mapping to confirm: for each column of the list, the product field it feeds (with its unit, or
 * the column that holds each row's unit and then feeds no field itself,
 * or category level, for the one category column whose cells hold paths which end is the top level, and
 * for a quantity or a supplier value whose values read two ways its number format), and below the table the fields that
 * identify a product from one delivery to the next. A column can also carry a part of the product's supplier
 * value: kept apart for the scoring, never a field, never a key. Sales figures and private columns are kept from every
 * model; a line below the table names the figures that AI workers would see as extra fields.
 */
import {
  EXTRA_FIELD,
  IGNORE_FIELD,
  MAX_CATEGORY_LEVELS,
  PRIVATE_FIELD,
  PHOTO_FIELD,
  PRODUCT_FIELDS,
  SALES_FIELDS,
  SUPPLIER_FIELDS,
  isConfidentialField,
  isSalesField,
  isSupplierField,
  type MappingColumnSpec
} from '../../../../shared/orchestration'
import type { ColumnInfo, Mapping, NumberWhy } from './api'
import { categorySpec } from './categorySpec'
import { extraFigures } from './confidentialColumns'
import { numberSpec, showsNumberPick } from './numberFormat'
import NumberFormatPick from './NumberFormatPick'
import { keptUnitColumn, unitOf, unitSources } from './unitColumn'
import UnitPick, { hasUnit } from './UnitPick'

const KIND = new Map<string, string>(PRODUCT_FIELDS.map((f) => [f.id, f.kind]))
const LABEL = new Map<string, string>(PRODUCT_FIELDS.map((f) => [f.id, f.label]))

/** The longer reason, on hover, where the short one leaves something out. */
const WHY_MORE: Record<string, string> = {
  kinds:
    'Mapped as a count last time. Its values or its unit are a mass, volume, area or length, which are now read as such and compared per kg, l, m² or m.'
}

const WHY: Record<string, string> = {
  previous: 'as last time',
  kinds: 'was a count last time',
  data: 'from the values',
  header: 'from the header',
  model: 'proposed by the model',
  withheld: 'not sent to the model'
}

/** The key parts a mapping can offer: every mapped single field, and every column kept as extra that holds no
 *  other column's units. */
export function keyOptions(mapping: Mapping): { id: string; label: string }[] {
  const out: { id: string; label: string }[] = []
  for (const [label, spec] of Object.entries(mapping.columns)) {
    if (unitOf(mapping.columns, label).length) continue
    if (spec.field === EXTRA_FIELD) out.push({ id: `extra.${label}`, label: `${label} (extra)` })
    else if (
      spec.field !== IGNORE_FIELD &&
      spec.field !== 'category' &&
      spec.field !== PHOTO_FIELD &&
      !isSupplierField(spec.field) &&
      !isConfidentialField(spec.field)
    )
      out.push({ id: spec.field, label: LABEL.get(spec.field) ?? spec.field })
  }
  return out
}

interface Props {
  columns: ColumnInfo[]
  mapping: Mapping
  why: Record<string, string>
  numberWhy: Record<string, NumberWhy>
  /** The unit column a quantity had in the last delivery and this file does not have. */
  lostUnits: Record<string, string>
  /** The upload the mapping is for: a number format the person chooses is chosen for it. */
  uploadId: string
  onChange: (m: Mapping) => void
}

export default function MappingTable({
  columns,
  mapping,
  why,
  numberWhy,
  lostUnits,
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
    if (
      (KIND.has(spec.field) && spec.field !== 'category') ||
      spec.field === PHOTO_FIELD ||
      isSupplierField(spec.field) ||
      isSalesField(spec.field)
    )
      taken.set(spec.field, label)
  // A path in one cell is split into levels only while a single column is the category (normalize.py).
  const oneCategory = Object.values(mapping.columns).filter((s) => s.field === 'category').length === 1

  const options = keyOptions(mapping)
  const figures = extraFigures(columns, mapping)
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
              const unitFor = unitOf(mapping.columns, c.key)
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
                    {unitFor.length ? (
                      <span className="hint-sm">Unit of {unitFor.join(', ')}</span>
                    ) : (
                      <select
                        className="orch-select"
                        aria-label={`Field for ${c.key}`}
                        value={spec.field}
                        onChange={(e) => {
                          const field = e.target.value
                          // The column its units come from stays with a quantity; a number format chosen stays with the column; a column of numbers without one
                          // takes the one its values show.
                          const numbers = numberSpec(c, field, spec, numberWhy[c.key])
                          setColumn(
                            c.key,
                            field === 'category'
                              ? { ...categorySpec(c, 1), ...numbers }
                              : { field, ...keptUnitColumn(field, spec), ...numbers }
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
                        <option
                          value={PHOTO_FIELD}
                          disabled={taken.has(PHOTO_FIELD) && taken.get(PHOTO_FIELD) !== c.key}
                        >
                          Photo address
                        </option>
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
                        <optgroup label="No AI sees it">
                          {SALES_FIELDS.map((f) => (
                            <option
                              key={f.id}
                              value={f.id}
                              disabled={taken.has(f.id) && taken.get(f.id) !== c.key}
                            >
                              {f.label}
                            </option>
                          ))}
                          <option value={PRIVATE_FIELD}>Private</option>
                        </optgroup>
                        <option value={EXTRA_FIELD}>Extra field (AI sees it)</option>
                        <option value={IGNORE_FIELD}>Leave out</option>
                      </select>
                    )}
                  </td>
                  <td>
                    {hasUnit(kind) ? (
                      <UnitPick
                        column={c}
                        spec={spec}
                        kind={kind}
                        sources={unitSources(columns, mapping.columns, c.key)}
                        lost={lostUnits[c.key]}
                        onChange={(next) => setColumn(c.key, next)}
                      />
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
                                  ...numberSpec(c, 'category', spec, numberWhy[c.key])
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
      {figures.length ? (
        <p className="hint-sm" aria-label="Figures AI workers see">
          AI workers see extra fields: {figures.join(', ')}. For sales figures choose Sales revenue, Units
          sold or Private.
        </p>
      ) : null}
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
