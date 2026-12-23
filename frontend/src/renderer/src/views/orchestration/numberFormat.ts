/**
 * The number format of a column of numbers (a quantity, or the supplier value) in the column mapping: whether the column still waits for the person's
 * answer, what a column carries over when its field or unit changes, and the lines that tell why; after the
 * import, the format a product's value was read with. The backend makes the same decision and refuses a mapping
 * that leaves a column open (orchestration/number_format.py).
 */
import {
  PRODUCT_FIELDS,
  isSalesField,
  type MappingColumnSpec,
  type NumberFormat,
  type SupplierFieldId
} from '../../../../shared/orchestration'
import type { ColumnInfo, ColumnNumbers, NumberWhy } from './api'

const KIND = new Map<string, string>(PRODUCT_FIELDS.map((f) => [f.id, f.kind]))
const QUANTITY_KINDS = new Set(['mass', 'volume', 'area', 'length', 'count', 'content'])
const SUPPLIER_VALUE: SupplierFieldId = 'supplier_value'
const WORDS: Record<NumberFormat, string> = { decimal_comma: 'decimal comma', decimal_point: 'decimal point' }

/** For a product's value that read two ways ("1.000 g"): the format it was read with. */
export function readWith(format: NumberFormat): string {
  return `read with a ${WORDS[format]}`
}

/** Whether a column mapped to the field is read as numbers. */
function readsNumbers(field: string): boolean {
  return field === SUPPLIER_VALUE || isSalesField(field) || QUANTITY_KINDS.has(KIND.get(field) ?? '')
}

/** What the column's cells show, read as the field reads them. */
function numbersOf(column: ColumnInfo, field: string): ColumnNumbers {
  if (isSalesField(field)) return column.sales_numbers
  return field === SUPPLIER_VALUE ? column.supplier_numbers : column.numbers
}

/** The format the backend reads the column's ambiguous cells with, or null while that is open. An answer
 *  chosen for this upload counts whatever the cells show; one the cells contradict, or one given while this
 *  file writes the other way than the last delivery (`changed`), does not. */
export function decided(
  numbers: ColumnNumbers,
  spec: MappingColumnSpec,
  why: NumberWhy | undefined,
  uploadId: string
): NumberFormat | null {
  const answer = spec.number_format
  if (answer && (spec.number_format_upload === uploadId || numbers.shows.length === 0)) return answer
  const [only, ...more] = numbers.shows
  if (only && !more.length && why !== 'changed' && (!answer || answer === only)) return only
  return null
}

/** Whether the column waits for an answer before the changes can be shown. */
export function numberOpen(
  column: ColumnInfo,
  spec: MappingColumnSpec,
  why: NumberWhy | undefined,
  uploadId: string
): boolean {
  const numbers = numbersOf(column, spec.field)
  return readsNumbers(spec.field) && numbers.ambiguous > 0 && decided(numbers, spec, why, uploadId) === null
}

/** Whether the table shows the choice: where some value reads two ways, or an answer is there to see. */
export function showsNumberPick(
  column: ColumnInfo,
  spec: MappingColumnSpec,
  why: NumberWhy | undefined
): boolean {
  return (
    readsNumbers(spec.field) &&
    (numbersOf(column, spec.field).ambiguous > 0 || !!spec.number_format || why === 'changed')
  )
}

/** The number-format part of a column's spec when its field becomes `field`. The person's answer for this
 *  upload, or the format the last delivery was read with, is kept, also while the column is not read as numbers, so
 *  that switching back never replaces it. A format only read from the cells is read again for the new field, which may read other
 *  cells: the one sign they show where some cell needs it — never where this file contradicts the last delivery,
 *  which the person answers. */
export function numberSpec(
  column: ColumnInfo | undefined,
  field: string,
  had: MappingColumnSpec | undefined,
  why: NumberWhy | undefined
): Pick<MappingColumnSpec, 'number_format' | 'number_format_upload'> {
  if (had?.number_format && had.number_format_upload)
    return { number_format: had.number_format, number_format_upload: had.number_format_upload }
  if (had?.number_format && why === 'previous') return { number_format: had.number_format }
  const numbers = column && readsNumbers(field) ? numbersOf(column, field) : undefined
  if (numbers && why !== 'changed' && numbers.ambiguous > 0 && numbers.shows.length === 1)
    return { number_format: numbers.shows[0] }
  return {}
}

function amount(value: number, unit: string | null): string {
  return unit ? `${value} ${unit}` : String(value)
}

/** What the other columns of the file show: a hint for a column that cannot tell, never its answer (they
 *  often come from other systems). Null unless they agree on one sign. */
export function otherColumnsHint(columns: ColumnInfo[], label: string): string | null {
  const shown = columns.filter((c) => c.key !== label && c.numbers.shows.length === 1)
  const signs = new Set(shown.map((c) => c.numbers.shows[0]))
  if (signs.size !== 1) return null
  const [first] = shown
  const sign = first.numbers.shows[0]
  return `Other columns of this file write a ${WORDS[sign]}: ${first.key} has ‘${first.numbers.examples[sign][0]}’.`
}

/** The lines under the choice: why it is proposed or open, and what it makes of the values that read two
 *  ways. */
export function numberLines(
  column: ColumnInfo,
  spec: MappingColumnSpec,
  why: NumberWhy | undefined,
  uploadId: string,
  columns: ColumnInfo[]
): string[] {
  const { shows, examples, ambiguous, readings } = numbersOf(column, spec.field)
  const lines: string[] = []
  const reading = decided(numbersOf(column, spec.field), spec, why, uploadId)
  if (shows.length === 2)
    lines.push(
      `The column writes numbers both ways (‘${examples.decimal_comma[0]}’, ‘${examples.decimal_point[0]}’): one choice cannot read every value right.`
    )
  else if (shows.length === 1 && why === 'changed')
    lines.push(
      `This file writes ‘${examples[shows[0]][0]}’, the last delivery was read the other way: choose again.`
    )
  else if (shows.length === 1 && spec.number_format && spec.number_format !== shows[0])
    lines.push(`The values write ‘${examples[shows[0]][0]}’.`)
  else if (shows.length === 1) lines.push(`The column writes ‘${examples[shows[0]][0]}’.`)
  else if (why === 'previous' && spec.number_format) lines.push('As the last delivery was read.')
  for (const r of readings.slice(0, 2))
    lines.push(
      reading
        ? `‘${r.text}’ reads as ${amount(r[reading], r.unit)}.`
        : `‘${r.text}’ is ${amount(r.decimal_comma, r.unit)} with a decimal comma, ${amount(r.decimal_point, r.unit)} with a decimal point.`
    )
  if (ambiguous > 2) lines.push(`${ambiguous} values read either way.`)
  if (!reading && !shows.length) {
    const hint = otherColumnsHint(columns, column.key)
    if (hint) lines.push(hint)
  }
  return lines
}
