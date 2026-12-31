/**
 * The one fetch of product photos in flight, and the switch that stops it. Apart from the IPC handlers so the
 * settings mirror (main/settingsMirror.ts) reaches it without loading Electron's windows.
 */
let controller: AbortController | null = null

export const active = {
  get running(): boolean {
    return controller !== null
  },
  start(c: AbortController): () => void {
    controller = c
    return () => {
      if (controller === c) controller = null
    }
  },
  stop(): void {
    controller?.abort()
  }
}

/** Settings were written: with the photos switched off, a fetch in flight ends. */
export function photosSwitched(on: boolean): void {
  if (!on) active.stop()
}
