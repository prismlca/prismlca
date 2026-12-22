/**
 * The number format of one column of numbers: which sign its values use as the decimal one, so that a value
 * like "1.000 g" is read as a thousand grams or as one. Proposed from the column's own values; where they
 * cannot tell, it starts empty and the changes cannot be shown until the person chooses. A choice is made for
 * this upload: only such a choice may go against what the values show.
 */
import type { MappingColumnSpec, NumberFormat } from '../../../../shared/orchestration'
import type { ColumnInfo, NumberWhy } from './api'
import { numberLines, numberOpen } from './numberFormat'

interface Props {
  column: ColumnInfo
  spec: MappingColumnSpec
  why: NumberWhy | undefined
  uploadId: string
  /** Every column of the list: their values are a hint for a column that cannot tell. */
  columns: ColumnInfo[]
  onChange: (spec: MappingColumnSpec) => void
}

export default function NumberFormatPick({
  column,
  spec,
  why,
  uploadId,
  columns,
  onChange
}: Props): JSX.Element {
  const open = numberOpen(column, spec, why, uploadId)
  return (
    <div className="orch-mapping-level orch-number-format">
      <select
        className="orch-select"
        aria-label={`Number format for ${column.key}`}
        aria-invalid={open}
        title="1.000,5: decimal comma, 1,000.5: decimal point"
        value={spec.number_format ?? ''}
        onChange={(e) =>
          onChange({
            ...spec,
            number_format: e.target.value as NumberFormat,
            number_format_upload: uploadId
          })
        }
      >
        {spec.number_format ? null : (
          <option value="" disabled>
            Choose…
          </option>
        )}
        <option value="decimal_comma">1.000,5</option>
        <option value="decimal_point">1,000.5</option>
      </select>
      {numberLines(column, spec, why, uploadId, columns).map((line) => (
        <span key={line} className="hint-sm">
          {line}
        </span>
      ))}
    </div>
  )
}
