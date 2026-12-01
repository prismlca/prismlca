import { beforeEach, describe, expect, it } from 'vitest'
import { waitFor } from '@testing-library/react'
import { ReactFlow, ReactFlowProvider, type Node } from '@xyflow/react'

import { renderWithPrism } from '../test/render'
import { resetQueryCache } from '../lib/server/useQuery'
import { NODE_TYPES } from './canvasTypes'

/**
 * A locked card from BAFU or the own library is tinted in its source's chip colour, so the rarer
 * sources stand out among the grey ecoinvent cards before one is clicked. The kind comes from the
 * shared database list, not from the name: a model may be called anything.
 */
beforeEach(() => resetQueryCache())

const DATABASES = [
  { name: 'ecoinvent-3.12-cutoff', node_count: 3, read_only: true, kind: 'background' },
  { name: 'bafu-2026-v1', node_count: 3, read_only: true, kind: 'background' },
  { name: 'My processes', node_count: 1, read_only: false, kind: 'library' },
  { name: 'Bottle', node_count: 2, read_only: false, kind: 'foreground' },
  { name: 'Cling film', node_count: 2, read_only: false, kind: 'foreground' }
]

const card = (id: string, external: boolean, y: number, readOnly = external): Node => ({
  id,
  type: 'prism',
  position: { x: 0, y },
  width: 210,
  height: 60,
  data: { label: id, geo: 'RER', unit: 'kilogram', external, readOnly }
})

const mount = (nodes: Node[], databases: unknown = DATABASES): ReturnType<typeof renderWithPrism> =>
  renderWithPrism(
    <ReactFlowProvider>
      <ReactFlow nodes={nodes} edges={[]} nodeTypes={NODE_TYPES} />
    </ReactFlowProvider>,
    { routes: { 'GET /api/v1/databases': databases } }
  )

/** The card with this id. */
const cardOf = (root: HTMLElement, id: string): HTMLElement =>
  root.querySelector(`.react-flow__node[data-id="${id}"] .pnode`) as HTMLElement

describe('the source tint on a process card', () => {
  it('tints a locked BAFU card violet and a library card gold, and leaves ecoinvent grey', async () => {
    const root = mount([
      card('ecoinvent-3.12-cutoff/abc#0123456789ab', true, 0),
      card('bafu-2026-v1/c4db-22d0', true, 100),
      card('My processes/1', true, 200),
      // Revealed under an expanded BAFU box: the backend compares it with that box's database, so it
      // comes back as not external — and is a locked BAFU dataset all the same.
      card('bafu-2026-v1/def#bafu-2026-v1%2Fc4db-22d0', false, 300, true)
    ]).container
    await waitFor(() => expect(cardOf(root, 'My processes/1').className).toContain('src-lib'))

    expect(cardOf(root, 'bafu-2026-v1/c4db-22d0').className).toBe('pnode external src-bafu')
    expect(cardOf(root, 'bafu-2026-v1/def#bafu-2026-v1%2Fc4db-22d0').className).toBe(
      'pnode external src-bafu'
    )
    expect(cardOf(root, 'My processes/1').className).toBe('pnode external src-lib')
    expect(cardOf(root, 'ecoinvent-3.12-cutoff/abc#0123456789ab').className).toBe('pnode external')
    // The tint replaces the chip the card carried before: the meta line is region and unit again.
    expect(root.querySelector('.pnode-meta .chip')).toBeNull()
    expect(cardOf(root, 'My processes/1').querySelector('.pnode-meta')!.textContent).toBe('RER · kilogram')
  })

  it("tints neither the model's own processes nor a process of another model", async () => {
    // Another model's process is locked too, but it is a model, not a source. A model named like a
    // background must not borrow its tint either, and the library opened as a model is edited there,
    // not locked — its own cards stay plain.
    const root = mount(
      [
        card('Bottle/p1', false, 0),
        card('Cling film/f1', true, 100),
        card('bafu copy/x', true, 200),
        card('My processes/2', false, 300),
        card('bafu-2026-v1/c4db-22d0', true, 400) // the control: the list has landed once this one is tinted
      ],
      [...DATABASES, { name: 'bafu copy', node_count: 1, read_only: false, kind: 'foreground' }]
    ).container
    await waitFor(() => expect(cardOf(root, 'bafu-2026-v1/c4db-22d0').className).toContain('src-bafu'))
    expect(cardOf(root, 'Bottle/p1').className).toBe('pnode')
    expect(cardOf(root, 'Cling film/f1').className).toBe('pnode external')
    expect(cardOf(root, 'bafu copy/x').className).toBe('pnode external')
    expect(cardOf(root, 'My processes/2').className).toBe('pnode')
  })

  it('tints nothing while the database list is unknown, rather than guessing from the name', async () => {
    const { container: root, prism } = mount([card('bafu-2026-v1/c4db-22d0', true, 0)], {
      status: 500,
      body: { detail: 'down' }
    })
    // The card asked, the answer was a failure, and the card has rendered since.
    await waitFor(() => expect(prism.calls.some((c) => c.path === '/api/v1/databases')).toBe(true))
    await new Promise((r) => setTimeout(r, 20))
    expect(cardOf(root, 'bafu-2026-v1/c4db-22d0').className).toBe('pnode external')
  })
})
