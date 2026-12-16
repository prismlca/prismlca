import { beforeEach, describe, expect, it, vi } from 'vitest'
import { mkdtempSync, readFileSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

const userData = mkdtempSync(join(tmpdir(), 'prism-settings-experimental-'))

vi.mock('electron', () => ({ app: { getPath: () => userData } }))

const s = await import('./settings')
const FILE = join(userData, 'settings.json')

function start(stored: Record<string, unknown>): void {
  writeFileSync(FILE, JSON.stringify({ schema: 9, ...stored }))
  s.resetSettingsCache()
}

const onDisk = (): Record<string, unknown> =>
  JSON.parse(readFileSync(FILE, 'utf-8')) as Record<string, unknown>

describe('experimentalUnlocked', () => {
  beforeEach(() => start({}))

  it('is false in a fresh file', () => {
    expect(s.getSettings().experimentalUnlocked).toBe(false)
  })

  it('stays true once set, whatever is written later', () => {
    s.setSettings({ experimentalUnlocked: true })
    s.setSettings({ experimentalUnlocked: false })
    s.setSettings({ orchestrationEnabled: false })
    expect(s.getSettings().experimentalUnlocked).toBe(true)
    expect(onDisk().experimentalUnlocked).toBe(true)
  })

  it('is true while the orchestration mode is on, and stays so after it is switched off', () => {
    start({ orchestrationEnabled: true })
    expect(s.getSettings().experimentalUnlocked).toBe(true)
    s.setSettings({ orchestrationEnabled: false })
    s.resetSettingsCache()
    expect(s.getSettings()).toMatchObject({ orchestrationEnabled: false, experimentalUnlocked: true })
  })

  it('becomes true when the mode is switched on by any write', () => {
    s.setSettings({ orchestrationEnabled: true })
    s.setSettings({ orchestrationEnabled: false })
    expect(onDisk().experimentalUnlocked).toBe(true)
  })

  it('survives the one-time seed, which offers false for a key the file lacks', () => {
    start({ orchestrationEnabled: true })
    s.seedSettings({ experimentalUnlocked: false })
    expect(onDisk().experimentalUnlocked).toBe(true)
  })

  it('takes only a literal true', () => {
    start({ experimentalUnlocked: 'yes' })
    expect(s.getSettings().experimentalUnlocked).toBe(false)
  })
})
