import { describe, expect, it } from 'vitest'

import { TOOLS } from '../ai/tools'
import { validateToolArgs } from '../ai/argSchema'
import { MCP_DESCRIPTION_MAX } from './catalog'
import {
  MCP_ONLY_RUNNABLE,
  MCP_ONLY_TOOLS,
  MCP_REPORT_TOOLS,
  ORIENTATION_TOOL,
  REPORT_TOOLS_MAX
} from './ownTools'

describe('MCP-only tools', () => {
  it('stay a short list of their own: the bootstrap tool and at most three for reports', () => {
    // These tools are not counted against the chat registry's ceiling (ai/tools.test.ts) because
    // the chat never sees them — which is only an argument while the list stays this small. A
    // fourth report tool is a design question, not a number to raise.
    expect(REPORT_TOOLS_MAX).toBe(3)
    expect(MCP_REPORT_TOOLS.length).toBeLessThanOrEqual(REPORT_TOOLS_MAX)
    expect(MCP_ONLY_TOOLS.length).toBe(1 + MCP_REPORT_TOOLS.length)
    expect(MCP_ONLY_TOOLS[0].spec.function.name).toBe(ORIENTATION_TOOL)
  })

  it('share no name with the chat registry', () => {
    const registry = new Set(TOOLS.map((t) => t.spec.function.name))
    for (const t of MCP_ONLY_TOOLS)
      expect(registry.has(t.spec.function.name), t.spec.function.name).toBe(false)
  })

  it('have the shape of a registry tool, and a description a client does not cut', () => {
    for (const t of MCP_ONLY_TOOLS) {
      const f = t.spec.function
      expect(t.spec.type).toBe('function')
      expect(f.name).toMatch(/^[a-z][a-z0-9_]*$/)
      expect(f.description.length, f.name).toBeGreaterThan(30)
      // Whole, not shortened with a pointer to the tool notes: the placeholder grammar is in it.
      expect(f.description.length, f.name).toBeLessThanOrEqual(MCP_DESCRIPTION_MAX)
      expect((f.parameters as { type?: string }).type).toBe('object')
      expect(t.title).toBeTruthy()
    }
  })

  it('run through the executor unless the session answers them itself', () => {
    expect(Object.keys(MCP_ONLY_RUNNABLE)).toEqual(MCP_REPORT_TOOLS.map((t) => t.spec.function.name))
    expect(ORIENTATION_TOOL in MCP_ONLY_RUNNABLE).toBe(false)
  })

  it('declare schemas the shared argument check accepts and enforces', () => {
    const edit = MCP_ONLY_RUNNABLE.report_edit.spec.function.parameters
    expect(
      validateToolArgs('report_edit', edit, {
        action: 'edit',
        chapter: 'lcia',
        replacements: [{ old: 'a', new: 'b' }],
        text_version: 'v',
        snapshot_id: 's'
      })
    ).toBeNull()
    expect(validateToolArgs('report_edit', edit, { action: 'edit' })).toMatch(/chapter/)
    expect(validateToolArgs('report_edit', edit, { action: 'approve', chapter: 'lcia' })).toMatch(
      /edit.*revert/
    )
    const schema = MCP_ONLY_RUNNABLE.report_read.spec.function.parameters
    expect(validateToolArgs('report_read', schema, { action: 'read', chapters: ['lcia'] })).toBeNull()
    expect(validateToolArgs('report_read', schema, {})).toMatch(/action/)
    expect(validateToolArgs('report_read', schema, { action: 'read', chapters: 'lcia' })).toMatch(/chapters/)
  })
})
