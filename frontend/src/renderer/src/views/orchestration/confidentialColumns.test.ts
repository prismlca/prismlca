import { describe, expect, it } from 'vitest'

import type { ColumnInfo, Mapping } from './api'
import { columnsForModel, extraFigures, tickedAtFirst, withheld } from './confidentialColumns'

const column = (key: string, figures = false): ColumnInfo =>
  ({ key, examples: [`${key} value`], figures }) as unknown as ColumnInfo
const columns = [
  column('Name'),
  column('Turnover', true),
  column('Sold', true),
  column('Buyer'),
  column('Weight', true),
  column('CO2', true)
]
const mapping: Mapping = {
  sheet: null,
  columns: {
    Name: { field: 'name' },
    Turnover: { field: 'extra' },
    Sold: { field: 'units_sold' },
    Buyer: { field: 'private' },
    Weight: { field: 'net_content' },
    CO2: { field: 'supplier_value' }
  },
  key: ['name', 'extra.Turnover']
}

describe('the columns a model gets', () => {
  it('leaves sales figures and private columns out whatever is ticked, name and values', () => {
    const sent = columnsForModel(columns, mapping, new Set(columns.map((c) => c.key)))
    expect(sent.map((c) => c.key)).toEqual(['Name', 'Turnover', 'Weight', 'CO2'])
    expect(JSON.stringify(sent)).not.toMatch(/Sold|Buyer/)
    expect(sent.find((c) => c.key === 'CO2')?.examples).toEqual([])
  })

  it('starts unmapped figures unticked, whatever their header says', () => {
    expect(extraFigures(columns, mapping)).toEqual(['Turnover'])
    expect(tickedAtFirst(columns, mapping)).toEqual(['Name', 'Weight', 'CO2'])
  })

  it('makes an unticked extra field private and no key, and leaves mapped columns alone', () => {
    const held = withheld(columns, mapping, new Set(['Name']))
    expect(held.columns.Turnover).toEqual({ field: 'private' })
    expect(held.columns.Weight).toEqual({ field: 'net_content' })
    expect(held.key).toEqual(['name'])
    expect(withheld(columns, mapping, new Set(['Name', 'Turnover']))).toBe(mapping)
  })
})
