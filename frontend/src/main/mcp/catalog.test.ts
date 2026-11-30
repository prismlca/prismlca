import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'

import { TOOL_BY_NAME } from '../ai/tools'
import { MCP_EXCLUDED_TOOLS, isMcpTool, mcpToolDefs } from './catalog'
import { MCP_ONLY_TOOLS, ORIENTATION_TOOL } from './ownTools'

type ManifestTool = { name: string; surface?: 'api' | 'ui' | 'subagent' }
const manifest = JSON.parse(
  readFileSync(join(__dirname, '../../../../docs/ai-tool-manifest.json'), 'utf-8')
) as { tools: ManifestTool[] }

describe('MCP tool catalogue', () => {
  const all = mcpToolDefs({ distances: true, eurostat: true })
  const names = new Set(all.map((t) => t.name))

  it('offers every api and ui tool of the manifest, and none of the sub-agent tools', () => {
    for (const t of manifest.tools) {
      const surface = t.surface ?? 'api'
      if (surface === 'subagent') expect(names.has(t.name), t.name).toBe(false)
      else if (MCP_EXCLUDED_TOOLS.has(t.name)) expect(names.has(t.name), t.name).toBe(false)
      else expect(names.has(t.name), t.name).toBe(true)
    }
    // On top of the chat's tools: exactly the MCP-only ones, the bootstrap tool first and the report
    // tools after everything the chat shares.
    const extra = all.map((t) => t.name).filter((n) => !manifest.tools.some((t) => t.name === n))
    expect(extra).toEqual(MCP_ONLY_TOOLS.map((t) => t.spec.function.name))
    expect(extra).toEqual([ORIENTATION_TOOL, 'report_read', 'report_edit', 'report_outline'])
    expect(all.at(-1)!.name).toBe('report_outline')
  })

  it('keeps the MCP-only tools out of the chat registry, and lists them in the manifest apart', () => {
    for (const t of MCP_ONLY_TOOLS)
      expect(t.spec.function.name in TOOL_BY_NAME, t.spec.function.name).toBe(false)
    const listed = (manifest as { mcp_only_tools?: Array<{ name: string; description: string }> })
      .mcp_only_tools
    expect(listed?.map((t) => t.name)).toEqual(MCP_ONLY_TOOLS.map((t) => t.spec.function.name))
    for (const t of MCP_ONLY_TOOLS)
      expect(listed?.find((x) => x.name === t.spec.function.name)?.description).toBe(
        t.spec.function.description
      )
  })

  it('annotates the report reader as read-only and takes it away with nothing the chat switches', () => {
    const reader = all.find((t) => t.name === 'report_read')!
    expect(reader.annotations).toEqual({ readOnlyHint: true, destructiveHint: false, idempotentHint: true })
    expect(reader.title).toBe('Read reports')
    expect(reader._meta).toBeUndefined()
    expect(reader._note).toBeUndefined()
    expect(reader.inputSchema).toHaveProperty('properties.action')
  })

  it('puts orientation first and keeps our JSON schemas unchanged', () => {
    expect(all[0].name).toBe(ORIENTATION_TOOL)
    const search = all.find((t) => t.name === 'search_background')!
    expect(search.inputSchema).toHaveProperty('properties.query')
    expect(search.title).toBeTruthy()
  })

  it('annotates from the effects table and flags irreversible tools for the client', () => {
    const del = all.find((t) => t.name === 'delete_model')!
    expect(del.annotations).toMatchObject({ readOnlyHint: false, destructiveHint: true })
    expect(del._meta).toEqual({ 'anthropic/requiresUserInteraction': true })
    const read = all.find((t) => t.name === 'get_current_model')!
    expect(read.annotations).toMatchObject({ readOnlyHint: true, destructiveHint: false })
    expect(read._meta).toBeUndefined()
  })

  it('drops switched-off tools and the feature-gated ones exactly like the chat', () => {
    const some = mcpToolDefs({ disabledTools: ['edit_tags'], distances: false, eurostat: false })
    const n = new Set(some.map((t) => t.name))
    expect(n.has('edit_tags')).toBe(false)
    expect(n.has('distances')).toBe(false)
    expect(n.has('eurostat_eol')).toBe(false)
    expect(n.has('edit_process')).toBe(true)
  })

  it('keeps every description under the client cut-off and parks the rest in tool notes', () => {
    for (const t of all) expect(t.description.length, t.name).toBeLessThanOrEqual(2048)
    const shortened = all.filter((t) => t._note)
    expect(shortened.map((t) => t.name)).toContain('search_background')
    for (const t of shortened) {
      expect(t.description).toMatch(/Tool notes/)
      expect(t._note!.length).toBeGreaterThan(t.description.length)
      expect(t._note!.startsWith(t.description.slice(0, 200))).toBe(true)
    }
  })

  it('offers the report writer as a write, and not at all with its switch off', () => {
    const writer = all.find((t) => t.name === 'report_edit')!
    // Not read-only, not destructive: no card in the default mode, one in "ask before every change".
    expect(writer.annotations).toEqual({ readOnlyHint: false, destructiveHint: false })
    expect(writer._meta).toBeUndefined()
    expect(writer._note).toBeUndefined()
    expect(writer.title).toBe('Edit report chapters')
    const off = mcpToolDefs({ reportEdit: false }).map((t) => t.name)
    expect(off).not.toContain('report_edit')
    expect(off).toContain('report_read')
    expect(off).not.toContain('report_outline')
    // Absent means on: a catalogue built without the option carries the tool.
    expect(mcpToolDefs({}).map((t) => t.name)).toContain('report_edit')
    // The outline tool deletes, and says so to the client; the question itself is asked in the
    // app's window, so the client is not made to prompt on every call of the tool.
    const outline = all.find((t) => t.name === 'report_outline')!
    expect(outline.annotations).toEqual({ readOnlyHint: false, destructiveHint: true })
    expect(outline._meta).toBeUndefined()
    expect(outline._note).toBeUndefined()
  })

  it('isMcpTool follows the same rule', () => {
    expect(isMcpTool(ORIENTATION_TOOL)).toBe(true)
    expect(isMcpTool('report_read')).toBe(true)
    expect(isMcpTool('get_current_model')).toBe(true)
    expect(isMcpTool('research_web')).toBe(false)
    expect(isMcpTool('no_such_tool')).toBe(false)
  })
})
