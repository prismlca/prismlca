import { describe, expect, it, vi } from 'vitest'
import { fireEvent, screen, waitFor } from '@testing-library/react'

import type { MappingColumnSpec } from '../../../../shared/orchestration'
import { renderWithPrism } from '../../test/render'
import type { ColumnInfo, ColumnNumbers, Inspection, NumberWhy } from './api'
import ImportSheet from './ImportSheet'

/**
 * The number format of a column of numbers, as a person meets it in the import sheet: proposed where the
 * column's values show their decimal sign, asked where they cannot tell, asked again where the file writes
 * the other way than the last delivery — and kept through a unit, a field and the model's proposal.
 * Every list here is made up.
 */
const P = '/api/v1/orchestration/portfolios/pf'
const UPLOAD = 'b'.repeat(64)

const numbers = (over: Partial<ColumnNumbers> = {}): ColumnNumbers => ({
  shows: [],
  examples: { decimal_comma: [], decimal_point: [] },
  ambiguous: 0,
  readings: [],
  ...over
})
const ONE_KILO = { text: '1.000 g', unit: 'g', decimal_comma: 1000, decimal_point: 1 }

const column = (key: string, kind: string | null, n: ColumnNumbers, supplier = numbers()): ColumnInfo => ({
  key,
  position: 'A',
  examples: [],
  filled: 3,
  unique: key === 'SKU',
  gtin: false,
  kind,
  bare: false,
  units: false,
  path_order: null,
  path_example: null,
  numbers: n,
  supplier_numbers: supplier,
  sales_numbers: supplier,
  figures: false
})

function inspection(
  weight: ColumnNumbers,
  spec: MappingColumnSpec,
  numberWhy: Record<string, NumberWhy> = {},
  other: ColumnNumbers = numbers()
): Inspection {
  return {
    upload_id: UPLOAD,
    file: 'list.csv',
    kind: 'csv',
    sheets: [],
    sheet: null,
    records: 3,
    columns: [
      column('SKU', null, numbers()),
      column('Name', null, numbers()),
      column('Weight', 'mass', weight),
      column('Price', null, other)
    ],
    suggestion: {
      sheet: null,
      columns: {
        SKU: { field: 'article_no' },
        Name: { field: 'name' },
        Weight: spec,
        Price: { field: 'extra' }
      },
      key: ['article_no'],
      why: { SKU: 'header', Name: 'header', Weight: 'header', Price: 'none' },
      number_why: numberWhy
    }
  }
}

const preview = {
  stats: { rows: 3, new: 3, changed: 0, unchanged: 0, reappeared: 0, missing: 0, invalid: 0, warnings: 0 },
  key: ['article_no'],
  new: [],
  changed: [],
  reappeared: [],
  missing: [],
  invalid: [],
  warnings: []
}

function setup(
  inspected: Inspection,
  orchestration: Record<string, unknown> = {},
  previewReply: unknown = preview
) {
  return renderWithPrism(
    <ImportSheet portfolioId="pf" sourceId={null} onClose={() => {}} onImported={() => {}} />,
    {
      routes: {
        [`POST ${P}/uploads`]: { upload_id: UPLOAD },
        [`POST ${P}/inspect`]: inspected,
        [`POST ${P}/preview`]: previewReply,
        [`POST ${P}/import`]: { source_id: 's1', stats: preview.stats }
      },
      overrides: { orchestration }
    }
  )
}

async function chooseFile(): Promise<void> {
  const file = new File(['SKU;Name;Weight\n1;Cleaner;1.000 g\n'], 'list.csv', { type: 'text/csv' })
  fireEvent.change(screen.getByLabelText('Product list file'), { target: { files: [file] } })
  await screen.findByRole('table', { name: 'Column mapping' })
}

const pick = (): HTMLSelectElement => screen.getByLabelText('Number format for Weight') as HTMLSelectElement
const showChanges = (): HTMLButtonElement =>
  screen.getByRole('button', { name: 'Show changes' }) as HTMLButtonElement
type Sent = { mapping: { columns: Record<string, MappingColumnSpec> } }

describe('the number format of a quantity column', () => {
  it('is asked where the values cannot tell, with both readings, and the changes wait for the answer', async () => {
    const { prism } = setup(
      inspection(numbers({ ambiguous: 4, readings: [ONE_KILO] }), { field: 'mass_net' })
    )
    await chooseFile()
    expect(pick().value).toBe('')
    expect(
      screen.getByText('‘1.000 g’ is 1000 g with a decimal comma, 1 g with a decimal point.')
    ).toBeTruthy()
    expect(screen.getByText('4 values read either way.')).toBeTruthy()
    expect(showChanges().disabled).toBe(true)
    expect(screen.getByText('Choose the number format for Weight to see the changes.')).toBeTruthy()

    fireEvent.change(pick(), { target: { value: 'decimal_point' } })
    expect(showChanges().disabled).toBe(false)
    expect(screen.getByText('‘1.000 g’ reads as 1 g.')).toBeTruthy()
    fireEvent.click(showChanges())
    await screen.findByRole('button', { name: 'Import' })
    const sent = prism.calls.find((c) => c.path.endsWith('/preview'))!.body as Sent
    expect(sent.mapping.columns.Weight).toEqual({
      field: 'mass_net',
      number_format: 'decimal_point',
      number_format_upload: UPLOAD
    })
  })

  it('names what other columns write as a hint, never as the answer', async () => {
    const price = numbers({
      shows: ['decimal_comma'],
      examples: { decimal_comma: ['2,99 EUR'], decimal_point: [] }
    })
    setup(inspection(numbers({ ambiguous: 1, readings: [ONE_KILO] }), { field: 'mass_net' }, {}, price))
    await chooseFile()
    expect(
      screen.getByText('Other columns of this file write a decimal comma: Price has ‘2,99 EUR’.')
    ).toBeTruthy()
    expect(pick().value).toBe('')
    expect(showChanges().disabled).toBe(true)
  })

  it('is proposed where the values show it, says why, and stays through a change of unit and field', async () => {
    const shown = numbers({
      shows: ['decimal_comma'],
      examples: { decimal_comma: ['0,5 kg'], decimal_point: [] },
      ambiguous: 1,
      readings: [ONE_KILO]
    })
    const { prism } = setup(
      inspection(shown, { field: 'mass_net', number_format: 'decimal_comma' }, { Weight: 'data' })
    )
    await chooseFile()
    expect(pick().value).toBe('decimal_comma')
    expect(screen.getByText('The column writes ‘0,5 kg’.')).toBeTruthy()
    expect(screen.getByText('‘1.000 g’ reads as 1000 g.')).toBeTruthy()
    expect(showChanges().disabled).toBe(false)

    // Chosen against the values: said, and kept when the unit or the field changes
    fireEvent.change(pick(), { target: { value: 'decimal_point' } })
    expect(screen.getByText('The values write ‘0,5 kg’.')).toBeTruthy()
    fireEvent.change(screen.getByLabelText('Unit for Weight'), { target: { value: 'g' } })
    fireEvent.change(screen.getByLabelText('Field for Weight'), { target: { value: 'extra' } })
    expect(screen.queryByLabelText('Number format for Weight')).toBeNull()
    fireEvent.change(screen.getByLabelText('Field for Weight'), { target: { value: 'mass_gross' } })
    expect(pick().value).toBe('decimal_point')
    fireEvent.click(showChanges())
    await screen.findByRole('button', { name: 'Import' })
    const sent = prism.calls.find((c) => c.path.endsWith('/preview'))!.body as Sent
    expect(sent.mapping.columns.Weight).toEqual({
      field: 'mass_gross',
      number_format: 'decimal_point',
      number_format_upload: UPLOAD
    })
  })

  it('is asked again where this file writes the other way than the last delivery', async () => {
    const other = numbers({
      shows: ['decimal_point'],
      examples: { decimal_comma: [], decimal_point: ['0.5 kg'] },
      ambiguous: 1,
      readings: [ONE_KILO]
    })
    setup(inspection(other, { field: 'mass_net' }, { Weight: 'changed' }))
    await chooseFile()
    expect(pick().value).toBe('')
    expect(
      screen.getByText('This file writes ‘0.5 kg’, the last delivery was read the other way: choose again.')
    ).toBeTruthy()
    expect(showChanges().disabled).toBe(true)
    // Switching the field away and back does not answer it from the values
    fireEvent.change(screen.getByLabelText('Field for Weight'), { target: { value: 'extra' } })
    fireEvent.change(screen.getByLabelText('Field for Weight'), { target: { value: 'mass_net' } })
    expect(pick().value).toBe('')
    fireEvent.change(pick(), { target: { value: 'decimal_point' } })
    expect(showChanges().disabled).toBe(false)
  })

  it('a column writing both ways says so and waits for the answer', async () => {
    const both = numbers({
      shows: ['decimal_comma', 'decimal_point'],
      examples: { decimal_comma: ['0,5 kg'], decimal_point: ['0.5 kg'] },
      ambiguous: 1,
      readings: [ONE_KILO]
    })
    setup(inspection(both, { field: 'mass_net' }))
    await chooseFile()
    expect(
      screen.getByText(
        'The column writes numbers both ways (‘0,5 kg’, ‘0.5 kg’): one choice cannot read every value right.'
      )
    ).toBeTruthy()
    expect(showChanges().disabled).toBe(true)
  })

  it('is kept when the model proposes the mapping, which never decides it', async () => {
    const suggestMapping = vi.fn(async () => ({
      columns: { Weight: { field: 'mass_net', unit: 'g' } },
      key: []
    }))
    setup(inspection(numbers({ ambiguous: 1, readings: [ONE_KILO] }), { field: 'mass_net' }), {
      suggestMapping
    })
    await chooseFile()
    fireEvent.change(pick(), { target: { value: 'decimal_comma' } })
    fireEvent.click(screen.getByRole('button', { name: /Suggest with AI/ }))
    fireEvent.click(screen.getByRole('button', { name: /^Send \d+ column/ }))
    await waitFor(() =>
      expect((screen.getByLabelText('Unit for Weight') as HTMLSelectElement).value).toBe('g')
    )
    expect(pick().value).toBe('decimal_comma')
  })

  it('is asked for a supplier value by its own cells, and never sent to the model', async () => {
    const suggestMapping = vi.fn(async () => ({ columns: {}, key: [] }))
    const inspected = inspection(numbers(), { field: 'extra' })
    // "-2.500" is no quantity, but a supplier value that reads two ways
    const reading = { text: '-2.500', unit: null, decimal_comma: -2500, decimal_point: -2.5 }
    inspected.columns[2] = {
      ...column('Weight', null, numbers(), numbers({ ambiguous: 1, readings: [reading] })),
      examples: ['-2.500']
    }
    const { prism } = setup(inspected, { suggestMapping })
    await chooseFile()
    expect(screen.queryByLabelText('Number format for Weight')).toBeNull()
    fireEvent.change(screen.getByLabelText('Field for Weight'), { target: { value: 'supplier_value' } })
    expect(pick().value).toBe('')
    expect(
      screen.getByText('‘-2.500’ is -2500 with a decimal comma, -2.5 with a decimal point.')
    ).toBeTruthy()
    expect(showChanges().disabled).toBe(true)
    fireEvent.click(screen.getByRole('button', { name: /Suggest with AI/ }))
    fireEvent.click(screen.getByRole('button', { name: /^Send \d+ column/ }))
    await waitFor(() => expect(suggestMapping).toHaveBeenCalled())
    expect(JSON.stringify(suggestMapping.mock.calls)).not.toContain('2.5')

    fireEvent.change(pick(), { target: { value: 'decimal_comma' } })
    await waitFor(() => expect(showChanges().disabled).toBe(false))
    fireEvent.click(showChanges())
    await screen.findByRole('button', { name: 'Import' })
    const sent = prism.calls.find((c) => c.path.endsWith('/preview'))!.body as Sent
    expect(sent.mapping.columns.Weight).toEqual({
      field: 'supplier_value',
      number_format: 'decimal_comma',
      number_format_upload: UPLOAD
    })
  })

  it('read from the cells of a quantity does not answer for the supplier value, a person’s answer does', async () => {
    // "0,5 kg" shows the sign of a mass; as a supplier value, a number alone, it cannot be read and shows none
    const mass = numbers({
      shows: ['decimal_comma'],
      examples: { decimal_comma: ['0,5 kg'], decimal_point: [] },
      ambiguous: 1,
      readings: [{ text: '2.500', unit: null, decimal_comma: 2500, decimal_point: 2.5 }]
    })
    const inspected = inspection(
      mass,
      { field: 'mass_net', number_format: 'decimal_comma' },
      { Weight: 'data' }
    )
    inspected.columns[2] = column('Weight', 'mass', mass, numbers({ ambiguous: 1, readings: mass.readings }))
    setup(inspected)
    await chooseFile()
    expect(pick().value).toBe('decimal_comma')
    const field = screen.getByLabelText('Field for Weight')
    fireEvent.change(field, { target: { value: 'supplier_value' } })
    expect(pick().value).toBe('')
    expect(showChanges().disabled).toBe(true)
    fireEvent.change(field, { target: { value: 'mass_net' } })
    expect(pick().value).toBe('decimal_comma')
    fireEvent.change(pick(), { target: { value: 'decimal_point' } })
    fireEvent.change(field, { target: { value: 'supplier_value' } })
    expect(pick().value).toBe('decimal_point')
    expect(showChanges().disabled).toBe(false)
  })

  it('survives the model mapping the column to a category and the person mapping it back', async () => {
    const suggestMapping = vi.fn(async () => ({
      columns: { Weight: { field: 'category', level: 1 } },
      key: []
    }))
    const shown = numbers({
      shows: ['decimal_comma'],
      examples: { decimal_comma: ['0,5 kg'], decimal_point: [] },
      ambiguous: 1,
      readings: [ONE_KILO]
    })
    setup(inspection(shown, { field: 'mass_net', number_format: 'decimal_comma' }, { Weight: 'data' }), {
      suggestMapping
    })
    await chooseFile()
    fireEvent.change(pick(), { target: { value: 'decimal_point' } })
    fireEvent.click(screen.getByRole('button', { name: /Suggest with AI/ }))
    fireEvent.click(screen.getByRole('button', { name: /^Send \d+ column/ }))
    await waitFor(() => expect(screen.queryByLabelText('Number format for Weight')).toBeNull())
    fireEvent.change(screen.getByLabelText('Field for Weight'), { target: { value: 'mass_net' } })
    expect(pick().value).toBe('decimal_point')
  })

  it('imports with the mapping the shown changes were computed with', async () => {
    let release: (() => void) | undefined
    const slowPreview = (): Promise<unknown> =>
      new Promise((resolve) => {
        release = () => resolve(preview)
      })
    const { prism } = setup(
      inspection(numbers({ ambiguous: 1, readings: [ONE_KILO] }), { field: 'mass_net' }),
      {},
      slowPreview
    )
    await chooseFile()
    fireEvent.change(pick(), { target: { value: 'decimal_comma' } })
    fireEvent.click(showChanges())
    await waitFor(() => expect(release).toBeTruthy())
    // Changed while the comparison runs: the changes shown are still those of the first choice
    fireEvent.change(pick(), { target: { value: 'decimal_point' } })
    release!()
    fireEvent.click(await screen.findByRole('button', { name: 'Import' }))
    await waitFor(() => expect(prism.calls.some((c) => c.path.endsWith('/import'))).toBe(true))
    const sent = prism.calls.find((c) => c.path.endsWith('/import'))!.body as Sent
    expect(sent.mapping.columns.Weight.number_format).toBe('decimal_comma')
  })
})
