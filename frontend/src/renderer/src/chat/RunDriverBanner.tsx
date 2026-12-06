/**
 * The strip above the input of a chat something else drives: who it is, and "Take over" — which stops the
 * driver's work and hands the chat, and its model, to the person at the window. Stop stays where it always
 * is, in the input bar; on a driven chat it pauses the driver instead of cancelling one turn.
 */
import { useState } from 'react'

import type { RunDriverRecord } from '../../../shared/plan'

export default function RunDriverBanner({
  chatId,
  driver
}: {
  chatId: string
  driver: RunDriverRecord
}): JSX.Element {
  const [taking, setTaking] = useState(false)
  return (
    <div className="chat-driver" role="status">
      <span className="chat-driver-text">
        Driven by {driver.label}. It works on this model without anyone at the window; Stop pauses it.
      </span>
      <button
        className="btn sm"
        aria-label="Take over"
        disabled={taking}
        onClick={() => {
          setTaking(true)
          void window.prism.ai
            .takeOver(chatId)
            .catch(() => {})
            .finally(() => setTaking(false))
        }}
      >
        {taking ? 'Taking over…' : 'Take over'}
      </button>
    </div>
  )
}
