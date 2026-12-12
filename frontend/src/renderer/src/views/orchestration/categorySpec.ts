/**
 * A column's mapping as a category: its level, and the path order its values read in. However a column
 * becomes a category — by hand in the mapping table or from the model's proposal — it takes the order the
 * backend read from its values, so a list that writes "Shampoo > Hair care" is not imported upside down.
 */
import type { MappingColumnSpec } from '../../../../shared/orchestration'
import type { ColumnInfo } from './api'

export function categorySpec(column: ColumnInfo | undefined, level: number): MappingColumnSpec {
  return column?.path_order === 'leaf_first'
    ? { field: 'category', level, path_order: 'leaf_first' }
    : { field: 'category', level }
}
