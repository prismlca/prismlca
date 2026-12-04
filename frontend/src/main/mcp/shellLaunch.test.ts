/**
 * The Windows launch through explorer. Whether explorer really starts the app outside a client's job
 * cannot be shown on this platform; what is pinned here is the part that can go wrong silently: the
 * shortcut's command line must parse back into exactly the arguments the app expects, the bridge
 * hands explorer the shortcut rather than start the app itself, and every way the shell route can
 * fail ends in a reason to start the app directly, never in no app.
 */
import { EventEmitter } from 'node:events'
import type { ChildProcess, SpawnOptions } from 'node:child_process'
import { describe, expect, it, vi } from 'vitest'

import {
  markShellLaunch,
  startThroughShell,
  startedMarker,
  windowsCommandLine,
  type ShortcutSpec
} from './shellLaunch'

/** CommandLineToArgvW's rules for the arguments after the program name. */
function parseWindowsArgs(line: string): string[] {
  const out: string[] = []
  let cur = ''
  let inArg = false
  let quoted = false
  let i = 0
  while (i < line.length) {
    const ch = line[i]
    if (ch === '\\') {
      let n = 0
      while (line[i] === '\\') {
        n++
        i++
      }
      if (line[i] === '"') {
        cur += '\\'.repeat(Math.floor(n / 2))
        if (n % 2 === 1) {
          cur += '"'
          i++
        }
      } else cur += '\\'.repeat(n)
      inArg = true
      continue
    }
    if (ch === '"') {
      quoted = !quoted
      inArg = true
      i++
      continue
    }
    if (!quoted && (ch === ' ' || ch === '\t')) {
      if (inArg) out.push(cur)
      cur = ''
      inArg = false
      i++
      continue
    }
    cur += ch
    inArg = true
    i++
  }
  if (inArg) out.push(cur)
  return out
}

describe('windowsCommandLine', () => {
  it('leaves plain arguments as they are', () => {
    expect(windowsCommandLine(['--launched-by-bridge'])).toBe('--launched-by-bridge')
  })

  it.each([
    [['C:\\Users\\First Last\\Prism LCA\\out', '--launched-by-bridge']],
    [['C:\\Program Files\\PrismLCA\\', '--flag']],
    [['say "hi"', 'a\\"b', 'tab\there', '']],
    [['ends with two \\\\', 'C:\\plain\\path\\']]
  ])('parses back into the same arguments: %j', (args) => {
    expect(parseWindowsArgs(windowsCommandLine(args))).toEqual(args)
  })
})

function fakeChild(): ChildProcess & EventEmitter {
  const child = new EventEmitter() as ChildProcess & EventEmitter
  child.unref = vi.fn()
  return child
}

const DIR = 'C:\\Users\\First Last\\AppData\\Roaming\\prism-lca'
const MARKER = `${DIR}\\mcp-launch-42-abc.started`

/** Explorer and the app, faked: the app leaves its marker `markerAfter` polls after explorer ran. */
function deps(over: { written?: boolean; markerAfter?: number; env?: NodeJS.ProcessEnv } = {}) {
  const child = fakeChild()
  let polls = 0
  const writeShortcut = vi.fn((_path: string, _spec: ShortcutSpec) => over.written ?? true)
  const spawn = vi.fn((_c: string, _a: string[], _o: SpawnOptions) => {
    queueMicrotask(() => child.emit('spawn'))
    return child
  })
  const exists = vi.fn((path: string) => path === MARKER && polls++ >= (over.markerAfter ?? 0))
  const sleep = vi.fn(async () => {})
  const env = over.env ?? { SystemRoot: 'C:\\WINDOWS', PATH: 'C:\\WINDOWS' }
  return {
    child,
    writeShortcut,
    spawn,
    exists,
    sleep,
    env,
    appEnvVars: ['OPENROUTER_API_KEY', 'ANTHROPIC_API_KEY'],
    stamp: '42-abc',
    waitMs: 1000
  }
}

const APP = { command: 'C:\\Programs\\PrismLCA\\PrismLCA.exe', args: ['--launched-by-bridge'] }

describe('startThroughShell', () => {
  it('hands explorer a shortcut to the app, detached and hidden, and returns once the app marks its start', async () => {
    const d = deps({ markerAfter: 2 })
    expect(await startThroughShell(APP, DIR, d)).toBeNull()
    const shortcut = `${DIR}\\mcp-launch-42-abc.lnk`
    expect(d.writeShortcut).toHaveBeenCalledWith(shortcut, {
      target: APP.command,
      args: '--launched-by-bridge --bridge-launch-id=42-abc',
      cwd: DIR,
      description: 'PrismLCA, started for an MCP client'
    })
    expect(d.spawn).toHaveBeenCalledWith('C:\\WINDOWS\\explorer.exe', [shortcut], {
      detached: true,
      stdio: 'ignore',
      windowsHide: true
    })
    expect(d.child.unref).toHaveBeenCalled()
    expect(d.sleep).toHaveBeenCalledTimes(2)
  })

  it('quotes a dev checkout path with a space in the shortcut', async () => {
    const d = deps()
    await startThroughShell(
      { command: 'C:\\dev\\electron.exe', args: ['C:\\dev\\Prism LCA\\frontend'] },
      DIR,
      d
    )
    expect(d.writeShortcut.mock.calls[0][1].args).toBe(
      '"C:\\dev\\Prism LCA\\frontend" --bridge-launch-id=42-abc'
    )
  })

  it('finds explorer under C:\\Windows when the client passed no SystemRoot', async () => {
    const d = deps({ env: {} })
    await startThroughShell(APP, DIR, d)
    expect(d.spawn.mock.calls[0][0]).toBe('C:\\Windows\\explorer.exe')
  })

  it('names a setting explorer would drop, without starting explorer', async () => {
    const d = deps({ env: { SystemRoot: 'C:\\WINDOWS', PRISM_DATA_DIR: 'D:\\isolated' } })
    expect(await startThroughShell(APP, DIR, d)).toBe(
      'PRISM_DATA_DIR is set for this server, and explorer would not pass it on'
    )
    expect(d.writeShortcut).not.toHaveBeenCalled()
    expect(d.spawn).not.toHaveBeenCalled()
  })

  it('names provider keys set for this server, and never their values', async () => {
    const d = deps({ env: { SystemRoot: 'C:\\WINDOWS', Openrouter_Api_Key: 'sk-secret', PRISM_SEALED: '1' } })
    const reason = await startThroughShell(APP, DIR, d)
    expect(reason).toBe(
      'Openrouter_Api_Key, PRISM_SEALED are set for this server, and explorer would not pass them on'
    )
    expect(reason).not.toContain('sk-secret')
    expect(d.spawn).not.toHaveBeenCalled()
  })

  it('gives a reason when Windows refuses the shortcut', async () => {
    const d = deps({ written: false })
    expect(await startThroughShell(APP, DIR, d)).toMatch(/did not write the shortcut/)
    expect(d.spawn).not.toHaveBeenCalled()
  })

  it('gives a reason when explorer cannot be started', async () => {
    const d = deps()
    d.spawn.mockImplementation(() => {
      queueMicrotask(() => d.child.emit('error', new Error('spawn ENOENT')))
      return d.child
    })
    expect(await startThroughShell(APP, DIR, d)).toMatch(/explorer\.exe could not be started: spawn ENOENT/)
  })

  it('gives up on explorer when the app leaves no marker in time', async () => {
    const d = deps({ markerAfter: Infinity })
    expect(await startThroughShell(APP, DIR, d)).toBe('explorer did not start PrismLCA within 1 s')
    expect(d.sleep).toHaveBeenCalledTimes(4)
  })
})

describe('markShellLaunch', () => {
  it('leaves the marker the bridge waits for, with the process id', () => {
    const write = vi.fn()
    markShellLaunch(['PrismLCA.exe', '--launched-by-bridge', '--bridge-launch-id=42-abc'], DIR, write)
    expect(write).toHaveBeenCalledWith(MARKER, `${process.pid}\n`)
    expect(startedMarker(DIR, '42-abc')).toBe(MARKER)
  })

  it('writes nothing for an ordinary start or an id that is not one', () => {
    const write = vi.fn()
    markShellLaunch(['PrismLCA.exe'], DIR, write)
    markShellLaunch(['PrismLCA.exe', '--bridge-launch-id=..\\..\\evil'], DIR, write)
    markShellLaunch(['PrismLCA.exe', '--bridge-launch-id='], DIR, write)
    expect(write).not.toHaveBeenCalled()
  })

  it('takes a failed write quietly: the bridge then starts the app itself', () => {
    const write = vi.fn(() => {
      throw new Error('EACCES')
    })
    expect(() => markShellLaunch(['x', '--bridge-launch-id=1-a'], DIR, write)).not.toThrow()
  })
})
