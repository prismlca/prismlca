/**
 * The unit of one quantity column in the column mapping: from the values themselves, one unit for all rows, or each
 * row's own from another column of the list.
 */
import {
  AREA_UNITS,
  LENGTH_UNITS,
  MASS_UNITS,
  VOLUME_UNITS,
  type MappingColumnSpec
} from '../../../../shared/orchestration'
import type { ColumnInfo } from './api'
import { unitLines } from './unitColumn'

/** The units a measured field's column can name, by the field's kind. */
const MEASURED_UNITS: Record<string, readonly string[]> = {
  mass: MASS_UNITS,
  volume: VOLUME_UNITS,
  area: AREA_UNITS,
  length: LENGTH_UNITS
}

/** Marks a choice that is a column, so that a column named "ml" is not the unit ml. */
const COLUMN = 'column:'

interface Props {
  column: ColumnInfo
  spec: MappingColumnSpec
  kind: string
  /** The columns the units can come from. */
  sources: ColumnInfo[]
  /** The unit column the last delivery had and this file does not. */
  lost: string | undefined
  onChange: (spec: MappingColumnSpec) => void
}

/** Whether a field of this kind has a unit to choose. */
export function hasUnit(kind: string | undefined): kind is string {
  return kind === 'count' || kind === 'content' || (!!kind && kind in MEASURED_UNITS)
}

export default function UnitPick({ column, spec, kind, sources, lost, onChange }: Props): JSX.Element {
  const choose = (value: string): void => {
    const { unit: _unit, unit_column: _column, ...rest } = spec
    if (value.startsWith(COLUMN)) onChange({ ...rest, unit_column: value.slice(COLUMN.length) })
    else onChange(value ? { ...rest, unit: value } : rest)
  }
  const units = MEASURED_UNITS[kind] ?? []
  const counted = kind === 'count'
  return (
    <div className="orch-mapping-level orch-unit-pick">
      {counted && !spec.unit_column ? (
        <input
          className="orch-input orch-unit-input"
          aria-label={`Unit for ${column.key}`}
          placeholder="from the values"
          title="What is counted, for values without a unit: Wl, St, rolls"
          value={spec.unit ?? ''}
          onChange={(e) => onChange({ ...spec, unit: e.target.value.trim() ? e.target.value : undefined })}
        />
      ) : null}
      {!counted || sources.length ? (
        <select
          className="orch-select orch-unit-select"
          aria-label={counted ? `Unit column for ${column.key}` : `Unit for ${column.key}`}
          value={spec.unit_column ? COLUMN + spec.unit_column : counted ? '' : (spec.unit ?? '')}
          onChange={(e) => choose(e.target.value)}
        >
          <option value="">
            {counted
              ? 'the same for all rows'
              : kind === 'content'
                ? 'each value keeps its own unit'
                : 'from the values'}
          </option>
          {units.map((u) => (
            <option key={u} value={u}>
              {u}
            </option>
          ))}
          {sources.length ? (
            <optgroup label="Each row’s unit from a column">
              {sources.map((c) => (
                <option key={c.key} value={COLUMN + c.key}>
                  from column: {c.key}
                </option>
              ))}
            </optgroup>
          ) : null}
        </select>
      ) : null}
      {unitLines(column, spec, lost, sources).map((line) => (
        <span key={line} className="hint-sm">
          {line}
        </span>
      ))}
    </div>
  )
}
