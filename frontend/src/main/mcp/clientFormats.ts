/**
 * Which file format each client speaks: per client the text to paste by hand, the whole file after our
 * change, and the check whether the file already carries our entry. The formats themselves live in
 * clientConfig.ts (JSON, Codex's TOML) and clientConfigVibe.ts (Vibe's TOML).
 */
import {
  claudeCodeAddCommand,
  claudeDesktopSnippet,
  codexSnippet,
  jsonHasEntry,
  mergeCodexToml,
  mergeJsonConfig,
  tomlHasEntry,
  type BridgeCommand,
  type ClientId
} from './clientConfig'
import { mergeVibeToml, vibeHasEntry, vibeSnippet } from './clientConfigVibe'

export interface ClientFormat {
  /** The format's name, for the message when the user's file cannot be read as it. */
  kind: 'JSON' | 'TOML'
  snippet: (cmd: BridgeCommand) => string
  merge: (existing: string | null, cmd: BridgeCommand) => string
  configured: (existing: string | null, cmd: BridgeCommand) => boolean
}

export const CLIENT_FORMATS: Record<ClientId, ClientFormat> = {
  // Claude Code is set up with its own command; its file takes the same entry as Claude Desktop's.
  'claude-code': {
    kind: 'JSON',
    snippet: claudeCodeAddCommand,
    merge: mergeJsonConfig,
    configured: jsonHasEntry
  },
  codex: { kind: 'TOML', snippet: codexSnippet, merge: mergeCodexToml, configured: tomlHasEntry },
  'claude-desktop': {
    kind: 'JSON',
    snippet: claudeDesktopSnippet,
    merge: mergeJsonConfig,
    configured: jsonHasEntry
  },
  'mistral-vibe': { kind: 'TOML', snippet: vibeSnippet, merge: mergeVibeToml, configured: vibeHasEntry }
}
