/**
 * Which columns of a product list a model may see. Sales figures and private columns are kept from every model
 * (backend orchestration/confidential.py). Before the AI proposes a mapping, the person says column by column what
 * goes out; a column of figures nobody has mapped starts as staying here, because that is what sales figures look like
 * under any header.
 */
import {
  EXTRA_FIELD,
  PRIVATE_FIELD,
  isConfidentialField,
  isSupplierField,
  type MappingColumnSample
} from '../../../../shared/orchestration'
import type { ColumnInfo, Mapping } from './api'
import { unitOf } from './unitColumn'

const fieldOf = (mapping: Mapping, label: string): string => mapping.columns[label]?.field ?? EXTRA_FIELD

/** Whether the column is kept from every model, so that nobody can tick it. */
export const staysHere = (mapping: Mapping, label: string): boolean =>
  isConfidentialField(fieldOf(mapping, label))

/** An extra field that holds figures: every AI worker sees extra fields, and it may be a sales figure. */
export const extraFigures = (columns: ColumnInfo[], mapping: Mapping): string[] =>
  columns
    .filter(
      (c) => c.figures && fieldOf(mapping, c.key) === EXTRA_FIELD && !unitOf(mapping.columns, c.key).length
    )
    .map((c) => c.key)

/** The columns ticked at first: all that may go out, but no unmapped figures. */
export function tickedAtFirst(columns: ColumnInfo[], mapping: Mapping): string[] {
  const doubtful = new Set(extraFigures(columns, mapping))
  return columns.map((c) => c.key).filter((k) => !staysHere(mapping, k) && !doubtful.has(k))
}

/** What the request holds: the ticked columns only. A supplier value's column goes by its name alone. */
export function columnsForModel(
  columns: ColumnInfo[],
  mapping: Mapping,
  ticked: ReadonlySet<string>
): MappingColumnSample[] {
  return columns
    .filter((c) => ticked.has(c.key) && !staysHere(mapping, c.key))
    .map((c) => ({ key: c.key, examples: isSupplierField(fieldOf(mapping, c.key)) ? [] : c.examples }))
}

/** The mapping with every column that stayed here and would be an extra field marked private: whoever holds it back
 *  from this request does not mean to give it to the workers later. One that feeds a field keeps it. */
export function withheld(columns: ColumnInfo[], mapping: Mapping, ticked: ReadonlySet<string>): Mapping {
  const kept = columns.filter(
    (c) =>
      !ticked.has(c.key) && fieldOf(mapping, c.key) === EXTRA_FIELD && !unitOf(mapping.columns, c.key).length
  )
  if (!kept.length) return mapping
  return {
    ...mapping,
    columns: {
      ...mapping.columns,
      ...Object.fromEntries(kept.map((c) => [c.key, { field: PRIVATE_FIELD }]))
    },
    key: mapping.key.filter((k) => !kept.some((c) => k === `extra.${c.key}`))
  }
}
