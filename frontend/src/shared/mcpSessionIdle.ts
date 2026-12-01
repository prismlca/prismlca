/**
 * How long a session of an external agent may go without a call before PrismLCA ends it, and the
 * words for that span. Main ends the session (mcp/server.ts), the bridge tells its client why a call
 * found it gone (mcp/proxy.ts), and the External agents panel states the rule — one number for all
 * three, so the panel never promises a span the server does not keep.
 *
 * An hour: long past any pause a working agent makes (a question card waits at most fifteen
 * minutes, and a session with a call in flight is never ended), short enough that the panel stops
 * listing a client that has gone within the same sitting.
 */
export const MCP_SESSION_IDLE_MS = 60 * 60_000

/** The span in words: "an hour", "2 hours", "45 minutes". */
export function idleSpanText(ms: number = MCP_SESSION_IDLE_MS): string {
  const hours = ms / 3_600_000
  if (hours === 1) return 'an hour'
  if (hours > 1 && Number.isInteger(hours)) return `${hours} hours`
  const minutes = Math.max(1, Math.round(ms / 60_000))
  return `${minutes} minute${minutes === 1 ? '' : 's'}`
}
