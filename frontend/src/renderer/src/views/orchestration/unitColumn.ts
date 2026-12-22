/**
 * The unit in a column of its own ("Inhalt" 250, "Einheit" ml) in the column mapping: which columns a quantity can
 * take its units from, which quantities a column holds the units of, and what is left of that when another column's
 * field changes. A column that holds units feeds no field itself; the backend refuses a mapping that says otherwise
 * (orchestration/unit_column.py).
 */
import {
  EXTRA_FIELD,
  IGNORE_FIELD,
  PRODUCT_FIELDS,
  type MappingColumnSpec
} from '../../../../shared/orchestration'
import type { ColumnInfo, Mapping } from './api'

const QUANTITY_KINDS = new Set<string>(['mass', 'volume', 'area', 'length', 'count', 'content'])
const TAKES_UNITS = new Set<string>(PRODUCT_FIELDS.filter((f) => QUANTITY_KINDS.has(f.kind)).map((f) => f.id))

type Columns = Mapping['columns']

/** Whether a column with this spec is free to hold units. */
const free = (spec: MappingColumnSpec | undefined): boolean =>
  !spec || spec.field === EXTRA_FIELD || spec.field === IGNORE_FIELD

/** The quantity columns read with the units in this one. */
export function unitOf(columns: Columns, label: string): string[] {
  return Object.keys(columns).filter((k) => columns[k].unit_column === label)
}

/** The columns a quantity can take its units from, the ones whose values are units first. */
export function unitSources(all: ColumnInfo[], columns: Columns, label: string): ColumnInfo[] {
  const open = all.filter((c) => c.key !== label && free(columns[c.key]))
  return [...open.filter((c) => c.units), ...open.filter((c) => !c.units)]
}

/** The unit column a spec keeps when its field becomes `field`. */
export function keptUnitColumn(
  field: string,
  had: MappingColumnSpec | undefined
): Pick<MappingColumnSpec, 'unit_column'> {
  return had?.unit_column && TAKES_UNITS.has(field) ? { unit_column: had.unit_column } : {}
}

/** The columns without references to a unit column that feeds a field of its own by now. */
export function settledUnitColumns(columns: Columns): Columns {
  return Object.fromEntries(
    Object.entries(columns).map(([label, spec]) => {
      if (!spec.unit_column || (spec.unit_column !== label && free(columns[spec.unit_column])))
        return [label, spec]
      const { unit_column: _gone, ...rest } = spec
      return [label, rest]
    })
  )
}

/** What the table says under a quantity's unit: that the last delivery's unit column is gone, and that a column of
 *  this file holds units which these bare numbers, or one unit for all rows, are read without. */
export function unitLines(
  column: ColumnInfo,
  spec: MappingColumnSpec,
  lost: string | undefined,
  sources: ColumnInfo[]
): string[] {
  const lines: string[] = []
  if (lost) lines.push(`Last time ‘${lost}’ held the units; this file has no such column.`)
  const holding = sources.filter((c) => c.units).map((c) => `‘${c.key}’`)
  if ((column.bare || spec.unit) && !spec.unit_column && holding.length)
    lines.push(
      `${holding.join(' and ')} ${holding.length > 1 ? 'hold' : 'holds'} a unit for each row: choose it here if these numbers are in them.`
    )
  return lines
}
