import { useState } from 'react'
import { describe, expect, it } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'

import type { ColumnInfo, Mapping } from './api'
import MappingTable, { keyOptions } from './MappingTable'
import { settledUnitColumns, unitLines } from './unitColumn'

/**
 * The unit in a column of its own, as a person maps it: a quantity takes each row's unit from another column, and
 * that column then feeds no field and no key.
 */
const NO_NUMBERS: ColumnInfo['numbers'] = {
  shows: [],
  examples: { decimal_comma: [], decimal_point: [] },
  ambiguous: 0,
  readings: []
}
const column = (key: string, examples: string[], more: Partial<ColumnInfo> = {}): ColumnInfo => ({
  key,
  position: 'A',
  examples,
  filled: 3,
  unique: false,
  gtin: false,
  kind: null,
  bare: false,
  units: false,
  path_order: null,
  path_example: null,
  numbers: NO_NUMBERS,
  supplier_numbers: NO_NUMBERS,
  sales_numbers: NO_NUMBERS,
  figures: false,
  ...more
})
const COLUMNS = [
  column('Name', ['Shampoo']),
  column('Regal', ['A']),
  column('Inhalt', ['250', '100'], { bare: true }),
  column('Einheit', ['ml', 'g'], { units: true })
]
const START: Mapping = {
  sheet: null,
  columns: {
    Name: { field: 'name' },
    Regal: { field: 'extra' },
    Inhalt: { field: 'volume', unit: 'ml' },
    Einheit: { field: 'extra' }
  },
  key: ['name', 'extra.Einheit']
}

let current: Mapping
function Table({ lost = {} }: { lost?: Record<string, string> }): JSX.Element {
  const [mapping, setMapping] = useState(START)
  return (
    <MappingTable
      columns={COLUMNS}
      mapping={mapping}
      why={{}}
      numberWhy={{}}
      lostUnits={lost}
      uploadId="u"
      onChange={(m) => {
        current = m
        setMapping(m)
      }}
    />
  )
}
const pick = (name: string, value: string): void => {
  fireEvent.change(screen.getByLabelText(name), { target: { value } })
}

describe('a unit column in the mapping table', () => {
  it('is offered, taken instead of the one unit, and is neither a field nor a key then', () => {
    render(<Table />)
    expect(screen.getByText(/‘Einheit’ holds a unit for each row/)).toBeTruthy()
    const options = [...(screen.getByLabelText('Unit for Inhalt') as HTMLSelectElement).options]
    // The column that holds units stands first; columns that feed a field are not offered.
    expect(options.map((o) => o.text).filter((t) => t.startsWith('from column'))).toEqual([
      'from column: Einheit',
      'from column: Regal'
    ])
    pick('Unit for Inhalt', 'column:Einheit')
    expect(current.columns.Inhalt).toEqual({ field: 'volume', unit_column: 'Einheit' })
    expect(current.key).toEqual(['name'])
    expect(screen.getByText('Unit of Inhalt')).toBeTruthy()
    expect(screen.queryByLabelText('Field for Einheit')).toBeNull()
    expect(screen.queryByText(/holds a unit for each row/)).toBeNull()
  })

  it('stays while the column is a quantity, and is free again after', () => {
    render(<Table />)
    pick('Unit for Inhalt', 'column:Einheit')
    pick('Field for Inhalt', 'content')
    expect(current.columns.Inhalt).toEqual({ field: 'content', unit_column: 'Einheit' })
    pick('Field for Inhalt', 'count')
    expect(screen.queryByLabelText('Unit for Inhalt')).toBeNull()
    pick('Unit column for Inhalt', '')
    expect(current.columns.Inhalt).toEqual({ field: 'count' })
    expect(screen.getByLabelText('Unit for Inhalt')).toBeTruthy()
    pick('Unit column for Inhalt', 'column:Einheit')
    pick('Field for Inhalt', 'description')
    expect(current.columns.Inhalt).toEqual({ field: 'description' })
    expect(screen.getByLabelText('Field for Einheit')).toBeTruthy()
  })

  it('is pointed out beside one unit for all rows even where some values carry their own', () => {
    const mixed = { ...COLUMNS[2], bare: false }
    const lines = (spec: object): string[] =>
      unitLines(mixed, { field: 'volume', ...spec }, undefined, [COLUMNS[3]])
    expect(lines({ unit: 'ml' })).toHaveLength(1)
    expect(lines({})).toEqual([])
    expect(lines({ unit_column: 'Einheit' })).toEqual([])
  })

  it('says that the last delivery had another one', () => {
    render(<Table lost={{ Inhalt: 'ME' }} />)
    expect(screen.getByText('Last time ‘ME’ held the units; this file has no such column.')).toBeTruthy()
  })
})

describe('a mapping put together from two sources', () => {
  it('drops a unit column that feeds a field by now', () => {
    const columns: Mapping['columns'] = {
      Net: { field: 'mass_net', unit_column: 'UoM' },
      Size: { field: 'volume', unit_column: 'Brand' },
      UoM: { field: 'ignore' },
      Brand: { field: 'brand' }
    }
    const settled = settledUnitColumns(columns)
    expect(settled.Net).toEqual({ field: 'mass_net', unit_column: 'UoM' })
    expect(settled.Size).toEqual({ field: 'volume' })
    expect(keyOptions({ sheet: null, columns: settled, key: [] }).map((k) => k.id)).toEqual([
      'mass_net',
      'volume',
      'brand'
    ])
  })
})
