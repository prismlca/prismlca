import { EventEmitter } from 'node:events'

import type { IpcMain, WebContents } from 'electron'
import { describe, expect, it, vi } from 'vitest'

import { admitOnly } from './ipcSenders'

const windows = { app: {} as WebContents, hidden: {} as WebContents }

function world() {
  const handlers = new Map<string, (...a: unknown[]) => unknown>()
  const ipc = new EventEmitter() as unknown as IpcMain
  ipc.handle = ipc.handleOnce = ((c: string, fn: (...a: unknown[]) => unknown) =>
    void handlers.set(c, fn)) as IpcMain['handle']
  let current: WebContents | null = windows.app
  admitOnly(ipc, () => current)
  return { ipc, call: (c: string, e: unknown) => handlers.get(c)!(e, 1), gone: () => (current = null) }
}

describe('who may speak to the main process', () => {
  it("answers the app's window and nobody else", () => {
    const { ipc, call, gone } = world()
    const answer = vi.fn(() => 'ok')
    ipc.handle('settings:set', answer)
    expect(call('settings:set', { sender: windows.app, senderFrame: { parent: null } })).toBe('ok')
    expect(() => call('settings:set', { sender: windows.hidden })).toThrow('may not use the app')
    expect(() => call('settings:set', { sender: windows.app, senderFrame: { parent: {} } })).toThrow()
    gone()
    expect(() => call('settings:set', { sender: windows.app })).toThrow()
    expect(answer).toHaveBeenCalledTimes(1)
  })

  it('drops one-way messages of another window, and removing a listener still works', () => {
    const { ipc } = world()
    const heard = vi.fn()
    ipc.on('updates:saved', heard)
    ipc.emit('updates:saved', { sender: windows.hidden })
    expect(heard).not.toHaveBeenCalled()
    ipc.emit('updates:saved', { sender: windows.app })
    ipc.removeListener('updates:saved', heard)
    ipc.emit('updates:saved', { sender: windows.app })
    expect(heard).toHaveBeenCalledTimes(1)
  })
})
