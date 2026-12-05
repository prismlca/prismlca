import { describe, expect, it, vi } from 'vitest'
import { fireEvent, screen, waitFor } from '@testing-library/react'

import { renderWithPrism } from '../../test/render'
import ImportSheet from './ImportSheet'

/**
 * The import as a person goes through it: choose a file, confirm the mapping (changing one column on
 * the way), see the changes, import. The file picker itself is the platform's; the test hands the input
 * a file the way the picker does.
 */
const P = '/api/v1/orchestration/portfolios/pf'

const inspection = {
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
      kind: null
    },
    {
      key: 'Bezeichnung',
      position: 'B',
      examples: ['Shampoo'],
      filled: 3,
      unique: true,
      gtin: false,
      kind: null
    },
    {
      key: 'Inhalt',
      position: 'C',
      examples: ['250 ml'],
      filled: 3,
      unique: false,
      gtin: false,
      kind: 'volume'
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
    why: { 'Art.-Nr.': 'data', Bezeichnung: 'none', Inhalt: 'data' }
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

function setup(sourceId: string | null = null) {
  const onImported = vi.fn()
  const view = renderWithPrism(
    <ImportSheet portfolioId="pf" sourceId={sourceId} onClose={() => {}} onImported={onImported} />,
    {
      routes: {
        [`POST ${P}/uploads`]: { upload_id: inspection.upload_id },
        [`POST ${P}/inspect`]: inspection,
        [`POST ${P}/preview`]: preview,
        [`POST ${P}/import`]: { source_id: 's1', stats: preview.stats }
      }
    }
  )
  return { ...view, onImported }
}

async function chooseFile(): Promise<void> {
  const file = new File(['Art.-Nr.;Bezeichnung;Inhalt\nA-1;Shampoo;250 ml\n'], 'list.csv', {
    type: 'text/csv'
  })
  fireEvent.change(screen.getByLabelText('Product list file'), { target: { files: [file] } })
  await screen.findByRole('table', { name: 'Column mapping' })
}

describe('importing a product list', () => {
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

  it('switching a column to a field another column holds is not offered', async () => {
    setup()
    await chooseFile()
    const select = screen.getByLabelText('Field for Bezeichnung') as HTMLSelectElement
    const option = [...select.options].find((o) => o.value === 'article_no')!
    expect(option.disabled).toBe(true)
  })
})
