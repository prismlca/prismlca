/**
 * A view that shows what runs change reads it again while one moves on: a model published, given back to review or
 * left outdated shows without leaving the tab. At most once every `ms`, so a large run's many steps cost one read.
 */
import { useEffect } from 'react'

export function useRunReload(read: () => void, ms = 2000): void {
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | null = null
    const off = window.prism.orchestration.onRunChanged(() => {
      timer ??= setTimeout(() => {
        timer = null
        read()
      }, ms)
    })
    return () => {
      off()
      if (timer) clearTimeout(timer)
    }
  }, [read, ms])
}
