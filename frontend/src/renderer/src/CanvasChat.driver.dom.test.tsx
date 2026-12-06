import { beforeEach, describe, expect, it, vi } from 'vitest'
import { act, fireEvent, screen, waitFor } from '@testing-library/react'
import type CanvasChatType from './CanvasChat'
import { renderWithPrism } from './test/render'

/**
 * A chat driven by a batch run: the panel says who drives it, the composer takes no message, Stop pauses
 * the run (ai.cancel on the chat) and "Take over" hands the model back. The driver may already be there
 * when the chat is shown, or arrive while it is open; both come from main.
 */

type CanvasChatT = typeof CanvasChatType
let CanvasChat: CanvasChatT

beforeEach(async () => {
  vi.resetModules()
  CanvasChat = (await import('./CanvasChat')).default
})

const DRIVER = { kind: 'batch-run', id: 'r1', label: 'the batch run “Range”' }

const routes = {
  'GET /api/v1/ai/chats/m': { chats: [{ id: 'c1' }] },
  'GET /api/v1/ai/chats/m/:id': { id: 'c1', title: '', messages: [] },
  'GET /api/v1/ai/skills': { skills: [] },
  'GET /api/v1/study': { compared_with: [] },
  'GET /api/v1/databases': [],
  'GET /api/v1/databases/folders': { folders: [], of: {} }
}

function mount(driver: typeof DRIVER | null) {
  const cancel = vi.fn(async () => undefined)
  const takeOver = vi.fn(async () => ({ ok: true }))
  const r = renderWithPrism(<CanvasChat onJump={() => {}} activeDb="m" backgroundDbs={[]} />, {
    routes,
    overrides: { ai: { driverOf: async () => driver, cancel, takeOver } }
  })
  return { ...r, cancel, takeOver }
}

describe('a chat driven by a batch run', () => {
  it('says who drives it, takes no message, and Stop and Take over reach main', async () => {
    const { cancel, takeOver } = mount(DRIVER)
    await screen.findByText(/Driven by the batch run “Range”/)
    const box = screen.getByRole('textbox')
    expect(box).toBeDisabled()
    expect(box.getAttribute('placeholder')).toMatch(/take over to write here/)

    fireEvent.click(screen.getByTitle('Stop'))
    await waitFor(() => expect(cancel).toHaveBeenCalledWith('c1'))

    fireEvent.click(screen.getByRole('button', { name: 'Take over' }))
    await waitFor(() => expect(takeOver).toHaveBeenCalledWith('c1'))
  })

  it('follows the driver as main reports it, and gives the composer back when it leaves', async () => {
    const { prism } = mount(null)
    const box = await screen.findByRole('textbox')
    await waitFor(() => expect(box).not.toBeDisabled())
    expect(screen.queryByRole('button', { name: 'Take over' })).toBeNull()

    act(() => prism.emit({ chatId: 'c1', type: 'driver', driver: DRIVER }))
    await screen.findByRole('button', { name: 'Take over' })
    expect(screen.getByRole('textbox')).toBeDisabled()

    act(() => prism.emit({ chatId: 'c1', type: 'driver', driver: null }))
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Take over' })).toBeNull())
    expect(screen.getByRole('textbox')).not.toBeDisabled()
  })
})
