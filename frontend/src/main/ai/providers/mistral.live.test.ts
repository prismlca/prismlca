/**
 * LIVE check of the Mistral transport against the real API — what the fixtures in mistral.test.ts cannot
 * show: that every catalogue row answers through Chat Completions with the parameters we send (effort,
 * a function tool), that a tool round goes back without its thinking, and that the web
 * search runs through the Conversations API and names its lookups.
 * **Opt-in and paid**: skipped unless PRISM_MISTRAL_LIVE=1 and MISTRAL_API_KEY is set. Eight short requests
 * and one search, a few cents:
 *
 *     PRISM_MISTRAL_LIVE=1 MISTRAL_API_KEY=… npx vitest run src/main/ai/providers/mistral.live.test.ts
 */
import { describe, expect, it, vi } from 'vitest'

vi.mock('electron', () => ({
  app: { getPath: () => '/tmp/prism-mistral-live', getAppPath: () => '/tmp/prism-mistral-live' }
}))

const KEY = process.env.MISTRAL_API_KEY?.trim() ?? ''
const LIVE = process.env.PRISM_MISTRAL_LIVE === '1' && !!KEY

const { runChatStream } = await import('./engine')
const { mistralTransport } = await import('./mistral')
const { getModels } = await import('../models')
import type { ChatMessage, StreamChatOpts, StreamEvent } from './types'

async function collect(opts: Partial<StreamChatOpts> & { model: string }): Promise<StreamEvent[]> {
  const events: StreamEvent[] = []
  for await (const ev of runChatStream(mistralTransport, { messages: [], temperature: null, ...opts }, KEY))
    events.push(ev)
  return events
}

const DENSITY_TOOL = {
  type: 'function' as const,
  function: {
    name: 'get_density',
    description: 'Look up the density of a material in kg/m3.',
    parameters: {
      type: 'object',
      properties: { material: { type: 'string' } },
      required: ['material']
    }
  }
}

describe.skipIf(!LIVE)('Mistral transport, live', () => {
  const rows = getModels().filter((m) => m.provider === 'mistral')

  it.each(rows.map((m) => [m.id, m.reasoningEfforts?.[0]] as const))(
    '%s calls a tool and answers its result, priced',
    { timeout: 180_000 },
    async (model, effort) => {
      const ask: ChatMessage[] = [
        { role: 'system', content: 'Use the tools. Answer in one sentence.' },
        { role: 'user', content: 'What is the density of PET? Use get_density.' }
      ]
      const first = await collect({
        model,
        messages: ask,
        tools: [DENSITY_TOOL],
        reasoningEffort: effort
      })
      const calls = first.find((e) => e.type === 'tool_calls')
      expect(calls?.type).toBe('tool_calls')
      if (calls?.type !== 'tool_calls') return
      expect(calls.calls[0].name).toBe('get_density')
      expect(JSON.parse(calls.calls[0].arguments)).toHaveProperty('material')
      const second = await collect({
        model,
        tools: [DENSITY_TOOL],
        reasoningEffort: effort,
        messages: [
          ...ask,
          {
            role: 'assistant',
            content: null,
            tool_calls: calls.calls.map((c) => ({
              id: c.id,
              type: 'function' as const,
              function: { name: c.name, arguments: c.arguments }
            }))
          },
          ...calls.calls.map((c) => ({ role: 'tool' as const, tool_call_id: c.id, content: '1380 kg/m3' }))
        ]
      })
      const text = second.flatMap((e) => (e.type === 'delta' ? [e.text] : [])).join('')
      expect(text).toMatch(/1[,.]?380/)
      const usage = second.find((e) => e.type === 'usage')
      expect(usage?.type === 'usage' && usage.usage.estimated).toBe(true)
      expect(usage?.type === 'usage' && (usage.usage.cost ?? 0) > 0).toBe(true)
    }
  )

  it(
    'searches the web through the Conversations API and names its lookups',
    { timeout: 180_000 },
    async () => {
      const events = await collect({
        model: 'mistral-large-4-0',
        webSearch: true,
        reasoningEffort: 'low',
        messages: [
          { role: 'system', content: 'You research. Search the web before answering.' },
          { role: 'user', content: 'What is the density of HDPE in kg/m3? One sentence with the source.' }
        ]
      })
      const found = events.find((e) => e.type === 'web_searches')
      const usage = events.find((e) => e.type === 'usage')
      console.log(
        JSON.stringify({ searches: found?.type === 'web_searches' ? found.searches : null, usage }, null, 1)
      )
      expect(found?.type).toBe('web_searches')
      if (found?.type !== 'web_searches') return
      expect(found.searches.some((s) => s.query && (s.results?.length ?? 0) > 0)).toBe(true)
      expect(usage?.type === 'usage' && usage.usage.server_tool_use?.web_search_requests).toBeGreaterThan(0)
    }
  )
})
