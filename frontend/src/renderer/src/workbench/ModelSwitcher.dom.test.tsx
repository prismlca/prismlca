import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { DatabaseInfo } from '../lib/api'
import { initAppSettings, setAS } from '../lib/appSettings'
import { resetFolders } from '../lib/modelFolders'
import { makePrism } from '../test/prism'
import ModelSwitcher, { type ModelSwitcherProps } from './ModelSwitcher'

const foldersReply = {
  folders: [
    { id: 'p', name: 'Packaging' },
    { id: 'pb', name: 'Bottles', parent: 'p' }
  ],
  of: { bottle: 'pb', 'bottle, refill': 'pb', tray: 'p' },
  max_depth: 4
}
const db = (name: string, kind = 'foreground', read_only = false): DatabaseInfo =>
  ({ name, kind, read_only }) as DatabaseInfo
const databases = [
  db('bottle'),
  db('bottle, refill'),
  db('chair'),
  db('tray'),
  db('ecoinvent', 'background', true),
  db('My processes', 'library')
]

const props = (over: Partial<ModelSwitcherProps> = {}): ModelSwitcherProps => ({
  project: 'default',
  databases,
  activeDb: 'bottle',
  onPick: vi.fn(),
  onShowOverview: vi.fn(),
  ...over
})
const field = (): HTMLElement => screen.getByRole('combobox', { name: 'Active model' })
const options = (): string[] => screen.queryAllByRole('option').map((o) => o.textContent ?? '')
const ctrlK = (target: Element | Window = window): boolean =>
  fireEvent.keyDown(target, { key: 'k', ctrlKey: true })

async function serveFolders(folders: unknown): Promise<void> {
  const fixture = makePrism({ 'GET /api/v1/databases/folders': folders })
  ;(window as unknown as { prism: unknown }).prism = fixture.prism
  await initAppSettings()
  await resetFolders()
}

beforeEach(async () => {
  await serveFolders(foldersReply)
  setAS({
    recentModels: [
      { project: 'default', db: 'tray', openedAt: '2026-01-03T18:00:00Z' },
      { project: 'default', db: 'bottle', openedAt: '2026-01-02T18:00:00Z' },
      { project: 'other', db: 'chair', openedAt: '2026-01-01T18:00:00Z' }
    ]
  })
})

describe('ModelSwitcher', () => {
  it('opens on the same folder and the last models, without background databases or the library', async () => {
    render(<ModelSwitcher {...props()} />)
    expect(field()).toHaveTextContent('bottle')
    await userEvent.click(field())
    const same = within(screen.getByRole('group', { name: 'Same folder' }))
    expect(same.getAllByRole('option').map((o) => o.textContent)).toEqual(['bottle', 'bottle, refill'])
    expect(same.getAllByRole('option')[0]).toHaveAttribute('aria-current', 'true')
    const last = within(screen.getByRole('group', { name: 'Last models' }))
    expect(last.getAllByRole('option').map((o) => o.textContent)).toEqual(['trayPackaging'])
  })

  it('opens the model that is clicked', async () => {
    const p = props()
    render(<ModelSwitcher {...p} />)
    await userEvent.click(field())
    await userEvent.click(screen.getByRole('option', { name: /refill/ }))
    expect(p.onPick).toHaveBeenCalledExactlyOnceWith('bottle, refill')
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(field()).toHaveFocus()
  })

  it('finds by name and path, and Enter opens the best hit', async () => {
    const p = props()
    render(<ModelSwitcher {...p} />)
    ctrlK()
    await userEvent.keyboard('cha')
    expect(options()).toEqual(['chair'])
    await userEvent.keyboard('{Backspace>3/}pack ref')
    expect(options()).toEqual(['bottle, refillPackaging / Bottles'])
    await userEvent.keyboard('{Enter}')
    expect(p.onPick).toHaveBeenCalledExactlyOnceWith('bottle, refill')
  })

  it('walks the rows with the arrow keys across both groups', async () => {
    const p = props()
    render(<ModelSwitcher {...p} />)
    await userEvent.click(field())
    const search = screen.getByRole('combobox', { name: 'Find a model' })
    expect(search).toHaveFocus()
    await userEvent.keyboard('{Enter}') // nothing marked yet
    expect(p.onPick).not.toHaveBeenCalled()
    await userEvent.keyboard('{ArrowDown}{ArrowDown}{ArrowDown}{ArrowDown}')
    const marked = screen.getByRole('option', { selected: true })
    expect(marked).toHaveTextContent('tray')
    expect(search).toHaveAttribute('aria-activedescendant', marked.id)
    await userEvent.keyboard('{Enter}')
    expect(p.onPick).toHaveBeenCalledExactlyOnceWith('tray')
  })

  it('does not reopen the model that is open already', async () => {
    const p = props()
    render(<ModelSwitcher {...p} />)
    await userEvent.click(field())
    await userEvent.keyboard('{ArrowDown}{Enter}')
    expect(p.onPick).not.toHaveBeenCalled()
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('opens on Ctrl+K from a text field, and Escape gives the focus back without reaching the page', async () => {
    const onKey = vi.fn()
    render(
      <>
        <textarea aria-label="Message" />
        <ModelSwitcher {...props()} />
      </>
    )
    const message = screen.getByRole('textbox', { name: 'Message' })
    message.focus()
    expect(ctrlK(message)).toBe(false) // taken
    expect(screen.getByRole('dialog', { name: 'Switch model' })).toBeTruthy()
    window.addEventListener('keydown', onKey)
    await userEvent.keyboard('{Escape}')
    window.removeEventListener('keydown', onKey)
    expect(onKey).not.toHaveBeenCalled()
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(message).toHaveFocus()
  })

  it.each(['modal-backdrop', 'chat-plus-menu', 'hl-menu'])(
    'stays shut on Ctrl+K while a .%s is open',
    (cls) => {
      render(
        <>
          <div className={cls} />
          <ModelSwitcher {...props()} />
        </>
      )
      ctrlK()
      expect(screen.queryByRole('dialog')).toBeNull()
    }
  )

  it('keeps the page’s keys away from the page, also on its buttons, and lets Ctrl+K shut it', async () => {
    const onKey = vi.fn()
    render(<ModelSwitcher {...props()} />)
    await userEvent.click(field())
    await userEvent.keyboard('{Tab}')
    const button = screen.getByRole('button', { name: 'Show all on the Overview' })
    expect(button).toHaveFocus()
    window.addEventListener('keydown', onKey)
    fireEvent.keyDown(button, { key: 'z', ctrlKey: true })
    fireEvent.keyDown(button, { key: 'Delete' })
    window.removeEventListener('keydown', onKey)
    expect(onKey).not.toHaveBeenCalled()
    ctrlK(button)
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('scrolls to the first hit when the search changes, as Enter opens it', async () => {
    const seen: (string | null)[] = []
    Element.prototype.scrollIntoView = function (this: Element) {
      seen.push(this.textContent)
    }
    try {
      render(<ModelSwitcher {...props()} />)
      await userEvent.click(field())
      await userEvent.keyboard('bott{ArrowDown}')
      expect(seen.at(-1)).toMatch(/^bottle, refill/)
      await userEvent.keyboard(' ')
      expect(seen.at(-1)).toMatch(/^bottlePack/)
    } finally {
      delete (Element.prototype as Partial<Element>).scrollIntoView
    }
  })

  it('is locked while a write is under way, and an open list shuts', async () => {
    const p = props()
    const { rerender } = render(<ModelSwitcher {...p} />)
    await userEvent.click(field())
    rerender(<ModelSwitcher {...p} busy />)
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(field()).toBeDisabled()
    ctrlK()
    rerender(<ModelSwitcher {...p} />)
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('shuts on a press outside, also one the page keeps to itself', async () => {
    render(
      <>
        <div data-page onPointerDown={(e) => e.stopPropagation()} />
        <ModelSwitcher {...props()} />
      </>
    )
    await userEvent.click(field())
    fireEvent.pointerDown(document.querySelector('[data-page]') as Element)
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('reaches the Overview with Tab', async () => {
    const p = props()
    render(<ModelSwitcher {...p} />)
    await userEvent.click(field())
    await userEvent.keyboard('{Tab}{Enter}')
    expect(p.onShowOverview).toHaveBeenCalledOnce()
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('folds a long folder and shows it whole on request', async () => {
    const many = Array.from({ length: 12 }, (_, i) => `variant ${i + 10}`)
    await serveFolders({ ...foldersReply, of: Object.fromEntries(many.map((m) => [m, 'pb'])) })
    render(<ModelSwitcher {...props({ databases: many.map((m) => db(m)), activeDb: 'variant 15' })} />)
    await userEvent.click(field())
    await waitFor(() => expect(options()).toHaveLength(8))
    expect(options()[0]).toBe('variant 15')
    await userEvent.click(screen.getByRole('button', { name: 'Show all 12 in this folder' }))
    expect(options()).toHaveLength(12)
    expect(screen.getByRole('combobox', { name: 'Find a model' })).toHaveFocus()
  })
})
