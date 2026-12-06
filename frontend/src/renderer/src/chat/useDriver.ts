/**
 * Who drives the chat on screen, when it is not this panel — a batch run working in the chat's model.
 * Read once when the chat is shown (a run may already be driving it) and kept current from the events
 * main sends whenever a chat's driver changes (ai/runHost.ts).
 */
import { useEffect, useState } from 'react'

import { onAiEvent } from '../lib/ai'
import type { RunDriverRecord } from '../../../shared/plan'

export function useDriver(chatId: string | null): RunDriverRecord | null {
  const [driver, setDriver] = useState<RunDriverRecord | null>(null)
  useEffect(() => {
    setDriver(null)
    if (!chatId) return
    let live = true
    window.prism.ai
      .driverOf(chatId)
      .then((d) => {
        if (live) setDriver(d)
      })
      .catch(() => {})
    const off = onAiEvent((ev) => {
      if (ev.type === 'driver' && ev.chatId === chatId) setDriver(ev.driver)
    })
    return () => {
      live = false
      off()
    }
  }, [chatId])
  return driver
}
