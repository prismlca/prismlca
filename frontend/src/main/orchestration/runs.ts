/**
 * The orchestration mode's model requests in flight, so that switching the mode off stops them where
 * they are rather than at the next batch. Kept apart from the IPC handlers (service.ts) so the settings
 * mirror can reach it without loading Electron's IPC.
 */

export const OFF = 'The orchestration mode is switched off (Settings → General → Experimental).'

const running = new Set<AbortController>()

/** Count a request or run as in flight until the returned function is called. */
export function track(controller: AbortController): () => void {
  running.add(controller)
  return () => {
    running.delete(controller)
  }
}

/** Settings were written (main/settingsMirror.ts): with the mode off, every request in flight is
 *  aborted, with OFF as the reason. */
export function orchestrationSwitched(on: boolean): void {
  if (on) return
  for (const controller of running) controller.abort(OFF)
}
