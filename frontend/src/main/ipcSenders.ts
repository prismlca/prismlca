/**
 * Who may speak to the main process: the app's own window, and only its top frame. Every channel (settings, the
 * backend bridge, the keys) is registered in its own module, so the check sits in front of all of them, installed
 * before the first one is registered. A hidden window that opens a foreign file (orchestration/photos/decoder.ts) has
 * no preload, but its renderer could still send native messages once a flaw in a decoder has given it away: those end
 * here.
 */
import type { IpcMain, IpcMainEvent, IpcMainInvokeEvent, WebContents } from 'electron'

type AnyEvent = Pick<IpcMainEvent | IpcMainInvokeEvent, 'sender' | 'senderFrame'> | undefined

export function admitOnly(ipc: IpcMain, appWindow: () => WebContents | null | undefined): void {
  const admitted = (e: AnyEvent): boolean => {
    const app = appWindow()
    return !!app && !!e && e.sender === app && !e.senderFrame?.parent
  }
  const guarded =
    (register: IpcMain['handle']): IpcMain['handle'] =>
    (channel, listener) =>
      register.call(ipc, channel, (event, ...args) => {
        if (!admitted(event)) throw new Error('This window may not use the app.')
        return listener(event, ...args)
      })
  ipc.handle = guarded(ipc.handle)
  ipc.handleOnce = guarded(ipc.handleOnce)
  // One-way messages arrive as events, whichever way their listener was added.
  const emit = ipc.emit
  ipc.emit = (channel, ...args) => admitted(args[0] as AnyEvent) && emit.call(ipc, channel, ...args)
}
