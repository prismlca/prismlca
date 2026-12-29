import { expect, it } from 'vitest'
import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { renderWithPrism } from '../test/render'
import type { DatabaseInfo } from '../lib/api'
import ComparisonPicker from './ComparisonPicker'

const fg = (name: string): DatabaseInfo => ({ name, node_count: 1, read_only: false, kind: 'foreground' })

it('groups the models like the Overview: folders inside folders, opened one by one or by a search', async () => {
  const user = userEvent.setup()
  renderWithPrism(<ComparisonPicker database="This one" onClose={() => {}} />, {
    routes: {
      'GET /api/v1/databases': ['This one', 'Carton', 'PET bottle', 'Loose one'].map(fg),
      'GET /api/v1/databases/folders': {
        folders: [
          { id: 'b', name: 'Bottles', parent: 'p' },
          { id: 'p', name: 'Packaging' }
        ],
        of: { Carton: 'p', 'PET bottle': 'b' }
      }
    }
  })
  const rows = (): string[] => screen.queryAllByRole('checkbox').map((r) => r.textContent ?? '')
  const packaging = await screen.findByRole('button', { name: /^Packaging/ })
  expect(rows()).toEqual(['Loose one1 process'])

  await user.click(packaging)
  expect(rows()).toEqual(['Carton1 process', 'Loose one1 process'])
  await user.click(screen.getByRole('button', { name: /^Bottles/ }))
  expect(rows()).toEqual(['PET bottle1 process', 'Carton1 process', 'Loose one1 process'])

  await user.click(packaging)
  await user.type(screen.getByPlaceholderText('Find a model…'), 'pet')
  expect(rows()).toEqual(['PET bottle1 process'])
})
