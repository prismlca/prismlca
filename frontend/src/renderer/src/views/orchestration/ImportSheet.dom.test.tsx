import { describe, expect, it, vi } from 'vitest'
import { fireEvent, screen, waitFor } from '@testing-library/react'

import type { MappingColumnSpec } from '../../../../shared/orchestration'
import { renderWithPrism } from '../../test/render'
import type { ColumnInfo, Inspection } from './api'
import ImportSheet from './ImportSheet'

/**
 * The import as a person goes through it: choose a file, confirm the mapping (changing one column on
 * the way), see the changes, import. The file picker itself is the platform's; the test hands the input
 * a file the way the picker does.
 */
const P = '/api/v1/orchestration/portfolios/pf'

/** A column whose values show nothing about their decimal sign and never read two ways. */
const NO_NUMBERS: ColumnInfo['numbers'] = {
  shows: [],
  examples: { decimal_comma: [], decimal_point: [] },
  ambiguous: 0,
  readings: []
}

const inspection: Inspection = {
  upload_id: 'a'.repeat(64),
  file: 'list.csv',
  kind: 'csv',
  sheets: [],
  sheet: null,
  records: 3,
  columns: [
    {
      key: 'Art.-Nr.',
      position: 'A',
      examples: ['A-1', 'A-2'],
      filled: 3,
      unique: true,
      gtin: false,
      kind: null,
      bare: false,
      units: false,
      path_order: null,
      path_example: null,
      numbers: NO_NUMBERS,
      supplier_numbers: NO_NUMBERS,
      sales_numbers: NO_NUMBERS,
      figures: false
    },
    {
      key: 'Bezeichnung',
      position: 'B',
      examples: ['Shampoo'],
      filled: 3,
      unique: true,
      gtin: false,
      kind: null,
      bare: false,
      units: false,
      path_order: null,
      path_example: null,
      numbers: NO_NUMBERS,
      supplier_numbers: NO_NUMBERS,
      sales_numbers: NO_NUMBERS,
      figures: false
    },
    {
      key: 'Inhalt',
      position: 'C',
      examples: ['250 ml'],
      filled: 3,
      unique: false,
      gtin: false,
      kind: 'volume',
      bare: false,
      units: false,
      path_order: null,
      path_example: null,
      numbers: NO_NUMBERS,
      supplier_numbers: NO_NUMBERS,
      sales_numbers: NO_NUMBERS,
      figures: false
    }
  ],
  suggestion: {
    sheet: null,
    columns: {
      'Art.-Nr.': { field: 'article_no' },
      Bezeichnung: { field: 'extra' },
      Inhalt: { field: 'volume' }
    },
    key: ['article_no'],
    why: { 'Art.-Nr.': 'data', Bezeichnung: 'none', Inhalt: 'data' },
    number_why: {}
  }
}

/** A list that writes its categories leaf first ("Shampoo > Hair care"), in two columns of the same kind. */
const pathColumn = (key: string): ColumnInfo => ({
  key,
  position: 'D',
  examples: ['Shampoo > Hair care', 'Liquid soap > Soap'],
  filled: 3,
  unique: false,
  gtin: false,
  kind: null,
  bare: false,
  units: false,
  path_order: 'leaf_first',
  path_example: ['Shampoo', 'Hair care'],
  numbers: NO_NUMBERS,
  supplier_numbers: NO_NUMBERS,
  sales_numbers: NO_NUMBERS,
  figures: false
})
const leafFirst: Inspection = {
  ...inspection,
  columns: [...inspection.columns, pathColumn('Category'), pathColumn('Warengruppe')],
  suggestion: {
    ...inspection.suggestion,
    columns: {
      ...inspection.suggestion.columns,
      Bezeichnung: { field: 'name' },
      Category: { field: 'category', level: 1, path_order: 'leaf_first' },
      Warengruppe: { field: 'extra' }
    },
    why: { ...inspection.suggestion.why, Category: 'header', Warengruppe: 'none' }
  }
}

const preview = {
  stats: { rows: 3, new: 1, changed: 1, unchanged: 1, reappeared: 0, missing: 1, invalid: 0, warnings: 0 },
  key: ['article_no'],
  new: [{ row: 4, key: 'A-4', name: 'Soap' }],
  changed: [
    {
      product_id: 'x',
      row: 2,
      key: 'A-1',
      name: 'Shampoo',
      reappeared: false,
      changes: [{ field: 'volume', before: { value: 0.25, unit: 'l' }, after: { value: 0.3, unit: 'l' } }]
    }
  ],
  reappeared: [],
  missing: [{ product_id: 'y', key: 'A-3', name: 'Old soap' }],
  invalid: [],
  warnings: []
}

function setup(
  sourceId: string | null = null,
  inspected: Inspection = inspection,
  orchestration: Record<string, unknown> = {},
  imported: unknown = { source_id: 's1', stats: preview.stats }
) {
  const onImported = vi.fn()
  const onClose = vi.fn()
  const view = renderWithPrism(
    <ImportSheet portfolioId="pf" sourceId={sourceId} onClose={onClose} onImported={onImported} />,
    {
      routes: {
        [`POST ${P}/uploads`]: { upload_id: inspection.upload_id },
        [`POST ${P}/inspect`]: inspected,
        [`POST ${P}/preview`]: preview,
        [`POST ${P}/import`]: imported
      },
      overrides: { orchestration }
    }
  )
  return { ...view, onImported, onClose }
}

async function chooseFile(): Promise<void> {
  const file = new File(['Art.-Nr.;Bezeichnung;Inhalt\nA-1;Shampoo;250 ml\n'], 'list.csv', {
    type: 'text/csv'
  })
  fireEvent.change(screen.getByLabelText('Product list file'), { target: { files: [file] } })
  await screen.findByRole('table', { name: 'Column mapping' })
}

describe('importing a product list', () => {
  it('cannot be closed while the import writes, so what it refuses still shows', async () => {
    let answer: (v: unknown) => void = () => undefined
    const pending = new Promise((resolve) => (answer = resolve))
    const supplier = { written: 0, skipped: 1, skipped_rows: [{ row: 2, key: 'A-1', why: 'no unit' }] }
    const { onImported, onClose } = setup(null, inspection, {}, () => pending)
    await chooseFile()
    fireEvent.click(screen.getByRole('button', { name: 'Show changes' }))
    await screen.findByText(/3 rows read/)
    fireEvent.click(screen.getByRole('button', { name: 'Import' }))
    await screen.findByText('Importing…')
    const x = screen.getByRole('button', { name: 'Close' }) as HTMLButtonElement
    expect(x.disabled).toBe(true)
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(onClose).not.toHaveBeenCalled()
    answer({ source_id: 's1', stats: preview.stats, supplier })
    await screen.findByText(/Row 2 \(A-1\): no unit/)
    expect(onImported).not.toHaveBeenCalled()
  })

  it('stays open on the supplier values the import did not take, and the list is read again on closing', async () => {
    const supplier = {
      written: 1,
      skipped: 2,
      skipped_rows: [
        { row: 3, key: 'A-2', why: 'the profile ticks no indicator to file the supplier value under' }
      ]
    }
    const { onImported } = setup(null, inspection, {}, { source_id: 's1', stats: preview.stats, supplier })
    await chooseFile()
    fireEvent.click(screen.getByRole('button', { name: 'Show changes' }))
    await screen.findByText(/3 rows read/)
    fireEvent.click(screen.getByRole('button', { name: 'Import' }))
    await screen.findByText(/supplier values were not taken/)
    expect(screen.getByText(/Row 3 \(A-2\): the profile ticks no indicator/)).toBeTruthy()
    expect(screen.getByText('The first 1 are listed.')).toBeTruthy()
    expect(onImported).not.toHaveBeenCalled()
    // The footer's Close and the ✕ both end the import: the list behind is read again.
    expect(screen.getAllByRole('button', { name: 'Close' })).toHaveLength(2)
    fireEvent.click(screen.getAllByRole('button', { name: 'Close' })[0])
    expect(onImported).toHaveBeenCalled()
  })

  it('maps, previews and imports with the mapping as confirmed', async () => {
    const { prism, onImported } = setup()
    await chooseFile()
    const upload = prism.calls.find((c) => c.path.endsWith('/uploads'))!
    expect((upload.body as { file: string; data_b64: string }).file).toBe('list.csv')
    expect(atob((upload.body as { data_b64: string }).data_b64)).toContain('A-1;Shampoo')

    fireEvent.change(screen.getByLabelText('Field for Bezeichnung'), { target: { value: 'name' } })
    fireEvent.click(screen.getByRole('button', { name: 'Show changes' }))
    await screen.findByText(/3 rows read/)
    expect(screen.getByText('volume: 0.25 l → 0.3 l')).toBeTruthy()
    expect(screen.getByText(/Missing products are kept and marked/)).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'Import' }))
    await waitFor(() => expect(onImported).toHaveBeenCalled())
    const commit = prism.calls.find((c) => c.path.endsWith('/import'))!
    expect(commit.body).toEqual({
      upload_id: inspection.upload_id,
      source_id: null,
      label: 'list',
      mapping: {
        sheet: null,
        columns: {
          'Art.-Nr.': { field: 'article_no' },
          Bezeichnung: { field: 'name' },
          Inhalt: { field: 'volume' }
        },
        key: ['article_no']
      }
    })
  })

  it('a refused mapping keeps the sheet open and says why', async () => {
    const { prism } = setup('s1')
    prism.setRoute(`POST ${P}/preview`, {
      status: 400,
      body: {
        error: {
          code: 'mapping_invalid',
          message: 'No column is mapped to the product name.',
          hint: 'Choose it.'
        }
      }
    })
    await chooseFile()
    fireEvent.click(screen.getByRole('button', { name: 'Show changes' }))
    await screen.findByText('No column is mapped to the product name. — Choose it.')
    expect(screen.getByRole('table', { name: 'Column mapping' })).toBeTruthy()
    // The next delivery of a list keeps its name: no name field.
    expect(screen.queryByText('Name of the list')).toBeNull()
  })

  it('a column of counts takes the unit named for it, and the preview says what was read as counts', async () => {
    const { prism, onImported } = setup()
    prism.setRoute(`POST ${P}/preview`, {
      ...preview,
      counted: [
        { kind: 'length', unit: 'm', rows: 2, examples: [{ row: 4, text: '30 m' }] },
        { kind: 'count', unit: 'Wl', rows: 3, examples: [] }
      ]
    })
    await chooseFile()
    fireEvent.change(screen.getByLabelText('Field for Bezeichnung'), { target: { value: 'name' } })
    fireEvent.change(screen.getByLabelText('Field for Inhalt'), { target: { value: 'count' } })
    fireEvent.change(screen.getByLabelText('Unit for Inhalt'), { target: { value: 'Wl' } })
    fireEvent.click(screen.getByRole('button', { name: 'Show changes' }))
    const kinds = (await screen.findByLabelText('Contents read as counts, areas or lengths')).textContent
    expect(kinds).toContain('Length in m: 2 rows, e.g. row 4 “30 m”')
    expect(kinds).toContain('Counted in Wl: 3 rows')
    fireEvent.click(screen.getByRole('button', { name: 'Import' }))
    await waitFor(() => expect(onImported).toHaveBeenCalled())
    const commit = prism.calls.find((c) => c.path.endsWith('/import'))!
    expect((commit.body as { mapping: { columns: Record<string, unknown> } }).mapping.columns.Inhalt).toEqual(
      {
        field: 'count',
        unit: 'Wl'
      }
    )
  })

  it('a model that names no unit leaves the unit column, one that maps that column takes it', async () => {
    const suggestMapping = vi
      .fn()
      .mockResolvedValueOnce({ columns: { Inhalt: { field: 'content' } }, key: ['article_no'] })
      .mockResolvedValueOnce({ columns: { Bezeichnung: { field: 'name' } }, key: [] })
    const paired: Inspection = {
      ...inspection,
      suggestion: {
        ...inspection.suggestion,
        columns: {
          ...inspection.suggestion.columns,
          Inhalt: { field: 'volume', unit_column: 'Bezeichnung' }
        }
      }
    }
    setup(null, paired, { suggestMapping })
    await chooseFile()
    fireEvent.click(screen.getByRole('button', { name: /Suggest with AI/ }))
    fireEvent.click(screen.getByRole('button', { name: /^Send \d+ column/ }))
    const unit = (): string => (screen.getByLabelText('Unit for Inhalt') as HTMLSelectElement).value
    await waitFor(() =>
      expect((screen.getByLabelText('Field for Inhalt') as HTMLSelectElement).value).toBe('content')
    )
    expect(unit()).toBe('column:Bezeichnung')
    fireEvent.click(screen.getByRole('button', { name: /Suggest with AI/ }))
    fireEvent.click(screen.getByRole('button', { name: /^Send \d+ column/ }))
    await screen.findByLabelText('Field for Bezeichnung')
    expect(unit()).toBe('')
  })

  it('sends only the ticked columns, and what stays here becomes private and keeps its field', async () => {
    const suggestMapping = vi.fn(async () => ({
      columns: { Bezeichnung: { field: 'volume' }, 'Art.-Nr.': { field: 'gtin' } },
      key: ['gtin']
    }))
    const listed: Inspection = {
      ...inspection,
      columns: [
        ...inspection.columns,
        { ...inspection.columns[0], key: 'Turnover', examples: ['918273'], figures: true }
      ],
      suggestion: {
        ...inspection.suggestion,
        columns: { ...inspection.suggestion.columns, Turnover: { field: 'extra' } }
      }
    }
    setup(null, listed, { suggestMapping })
    await chooseFile()
    expect(screen.getByLabelText('Figures AI workers see').textContent).toContain('Turnover')
    fireEvent.click(screen.getByRole('button', { name: /Suggest with AI/ }))
    expect(suggestMapping).not.toHaveBeenCalled()
    expect((screen.getByLabelText('Send Turnover') as HTMLInputElement).checked).toBe(false)
    fireEvent.click(screen.getByLabelText('Send Inhalt'))
    fireEvent.click(screen.getByRole('button', { name: 'Send 2 columns' }))
    const field = async (label: string): Promise<string> =>
      ((await screen.findByLabelText(`Field for ${label}`)) as HTMLSelectElement).value
    expect(await field('Art.-Nr.')).toBe('gtin')
    expect(JSON.stringify(suggestMapping.mock.calls)).not.toMatch(/918273|Turnover|250 ml|Inhalt/)
    expect(await field('Turnover')).toBe('private')
    expect(await field('Inhalt')).toBe('volume')
    expect(await field('Bezeichnung')).toBe('extra')
  })

  it('switching a column to a field another column holds is not offered', async () => {
    setup()
    await chooseFile()
    const select = screen.getByLabelText('Field for Bezeichnung') as HTMLSelectElement
    const option = [...select.options].find((o) => o.value === 'article_no')!
    expect(option.disabled).toBe(true)
  })

  it('a list that writes its paths leaf first is imported with the order turned round', async () => {
    const { prism } = setup(null, leafFirst)
    await chooseFile()
    const order = screen.getByLabelText('Path order for Category') as HTMLSelectElement
    expect(order.value).toBe('leaf_first')
    expect(screen.queryByText('The values read top level last')).toBeNull()
    expect(screen.getByText('Tree: Hair care › Shampoo')).toBeTruthy()
    // A level change keeps the order.
    fireEvent.change(screen.getByLabelText('Category level for Category'), { target: { value: '2' } })
    expect((screen.getByLabelText('Path order for Category') as HTMLSelectElement).value).toBe('leaf_first')

    // Turned back by hand: the values still say otherwise, and the table says so.
    fireEvent.change(order, { target: { value: 'root_first' } })
    expect(screen.getByText('The values read top level last')).toBeTruthy()
    expect(screen.getByText('Tree: Shampoo › Hair care')).toBeTruthy()
    fireEvent.change(screen.getByLabelText('Path order for Category'), { target: { value: 'leaf_first' } })

    // A second category column: each is one level, nothing is split, so there is no order to choose.
    fireEvent.change(screen.getByLabelText('Field for Warengruppe'), { target: { value: 'category' } })
    expect(screen.queryByLabelText('Path order for Category')).toBeNull()
    fireEvent.change(screen.getByLabelText('Field for Warengruppe'), { target: { value: 'extra' } })

    fireEvent.click(screen.getByRole('button', { name: 'Show changes' }))
    await screen.findByText(/3 rows read/)
    const sent = prism.calls.find((c) => c.path.endsWith('/preview'))!.body as {
      mapping: { columns: Record<string, MappingColumnSpec> }
    }
    expect(sent.mapping.columns.Category).toEqual({ field: 'category', level: 2, path_order: 'leaf_first' })
  })

  it('a column mapped to the category by the model or by hand takes the order its values read in', async () => {
    // The model sees five values and says nothing about the order.
    const suggestMapping = vi.fn(async () => ({
      columns: { Category: { field: 'category', level: 1 } },
      key: []
    }))
    const columns = { ...leafFirst.suggestion.columns, Category: { field: 'extra' } }
    setup(null, { ...leafFirst, suggestion: { ...leafFirst.suggestion, columns } }, { suggestMapping })
    await chooseFile()
    expect(screen.queryByLabelText('Path order for Category')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: /Suggest with AI/ }))
    fireEvent.click(screen.getByRole('button', { name: /^Send \d+ column/ }))
    await waitFor(() => expect(screen.getByLabelText('Path order for Category')).toBeTruthy())
    expect((screen.getByLabelText('Path order for Category') as HTMLSelectElement).value).toBe('leaf_first')

    fireEvent.change(screen.getByLabelText('Field for Category'), { target: { value: 'extra' } })
    fireEvent.change(screen.getByLabelText('Field for Warengruppe'), { target: { value: 'category' } })
    expect((screen.getByLabelText('Path order for Warengruppe') as HTMLSelectElement).value).toBe(
      'leaf_first'
    )
  })

  it('a column a person maps to the supplier value goes to the model without values and keeps its mapping', async () => {
    const suggestMapping = vi.fn(async () => ({
      columns: { Warengruppe: { field: 'name' } },
      key: []
    }))
    setup(null, leafFirst, { suggestMapping })
    await chooseFile()
    fireEvent.change(screen.getByLabelText('Field for Warengruppe'), { target: { value: 'supplier_value' } })
    fireEvent.click(screen.getByRole('button', { name: /Suggest with AI/ }))
    fireEvent.click(screen.getByRole('button', { name: /^Send \d+ column/ }))
    await waitFor(() => expect(suggestMapping).toHaveBeenCalled())
    const sent = (suggestMapping.mock.calls[0] as unknown[])[1] as Array<{ key: string; examples: string[] }>
    expect(sent.find((c) => c.key === 'Warengruppe')?.examples).toEqual([])
    expect(sent.find((c) => c.key === 'Category')?.examples.length).toBeGreaterThan(0)
    await waitFor(() =>
      expect((screen.getByLabelText('Field for Warengruppe') as HTMLSelectElement).value).toBe(
        'supplier_value'
      )
    )
    // Never a key: it is not offered as one.
    expect(screen.queryByRole('checkbox', { name: /Supplier value/ })).toBeNull()
  })

  it('a proposal by the model leaves the order of a column that is a category already as it is', async () => {
    const suggestMapping = vi.fn(async () => ({
      columns: { Category: { field: 'category', level: 2 } },
      key: []
    }))
    setup(null, leafFirst, { suggestMapping })
    await chooseFile()
    fireEvent.change(screen.getByLabelText('Path order for Category'), { target: { value: 'root_first' } })
    fireEvent.click(screen.getByRole('button', { name: /Suggest with AI/ }))
    fireEvent.click(screen.getByRole('button', { name: /^Send \d+ column/ }))
    await waitFor(() =>
      expect((screen.getByLabelText('Category level for Category') as HTMLSelectElement).value).toBe('2')
    )
    expect((screen.getByLabelText('Path order for Category') as HTMLSelectElement).value).toBe('root_first')
  })
})
