import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import {
  DEFAULT_ANTHROPIC_MODEL_ID,
  DEFAULT_GOOGLE_MODEL_ID,
  DEFAULT_MISTRAL_MODEL_ID,
  DEFAULT_OPENAI_MODEL_ID,
  defaultReviewModelFor
} from '../../shared/aiDefaults'
import { billedBy, labKey } from '../../shared/labKey'
import { priceFor, priceOn, unreportedWriteFactor } from './directModels'
import { RETIRED_MODELS } from '../../shared/retiredModels'
import { isSlow, MIN_STUDIES, RUN_TIMES, slowdown, type RunTimeMeasurement } from './measuredPace'
import { DEFAULT_MODEL_ID, findModel, getModels, isDirectOnlyId, modelBelongsTo } from './models'
import { providerDefaults } from './roleDefaults'

const AI_MODELS = getModels()

const LOGO_MAP = join(__dirname, '../../renderer/src/lib/labLogos.ts')

/** The renderer's rule, imported rather than copied: a copy kept "bare = OpenAI" after Google's bare
 *  ids arrived and failed the order test for a reason that had nothing to do with the order. */
const vendorOf = labKey

describe('lab logos', () => {
  it('are registered for every vendor in the catalogue', () => {
    // Checked from here because the renderer may not import from main, and read as text rather than
    // imported because the two live in separate tsconfig projects. Only the MAP is checked, never a
    // filename: `z-ai` deliberately resolves to `zai.svg`.
    //
    // The invariant is what matters. The map was written in July, `nvidia` and `qwen` joined later,
    // and a vendor with no entry renders as nothing at all — so the cost table quietly lost two
    // icons and it took a person noticing rather than anything in the build.
    const registered = readFileSync(LOGO_MAP, 'utf8')
    const vendors = [...new Set(AI_MODELS.map((m) => vendorOf(m.id)))]
    const unmapped = vendors.filter(
      (v) => !new RegExp(`(^|[\\s{])'?${v.replace(/[.\-]/g, '\\$&')}'?\\s*:`, 'm').test(registered)
    )
    expect(unmapped, `add a logo to LAB_LOGOS for: ${unmapped.join(', ')}`).toEqual([])
  })
})

/** The labs a direct provider's rows are shown under: its own, and for Mistral also the labs whose open
 *  models it hosts. */
const LABS_OF = {
  anthropic: ['anthropic'],
  google: ['google'],
  mistral: ['mistralai', 'z-ai', 'deepseek'],
  openai: ['openai']
} as const

describe.each(['anthropic', 'google', 'mistral', 'openai'] as const)(
  'the direct-%s half of the catalogue',
  (provider) => {
    const rows = AI_MODELS.filter((m) => m.provider === provider)

    it('exists, its ids are bare, and the ledger books them to this provider', () => {
      expect(rows.length).toBeGreaterThan(0)
      for (const m of rows) {
        expect(m.id.includes('/'), m.id).toBe(false)
        // The cost table has no provider column: it tells the halves apart by the id alone.
        expect(billedBy(m.id), m.id).toBe(provider)
        expect(LABS_OF[provider] as readonly string[], m.id).toContain(labKey(m.id))
      }
    })

    it('carries complete hand-maintained list prices on EVERY entry', () => {
      // Neither vendor reports a cost or has a pricing endpoint: this table is the only thing the
      // cost circuit breaker sees. A missing entry does not error anywhere — it silently blinds the
      // breaker and the ledger, which is exactly the failure this assertion exists to make loud.
      for (const m of rows) {
        expect(m.pricing, `${m.id} needs pricing {input, cachedInput, output}`).toBeDefined()
        expect(m.pricing!.input, m.id).toBeGreaterThan(0)
        expect(m.pricing!.cachedInput, m.id).toBeGreaterThan(0)
        expect(m.pricing!.output, m.id).toBeGreaterThan(0)
      }
    })

    it('dates its announced price changes in order, each one a complete price', () => {
      for (const m of rows) {
        const days = (m.priceChanges ?? []).map((c) => c.from)
        for (const d of days) expect(d, m.id).toMatch(/^\d{4}-\d{2}-\d{2}$/)
        expect(days, m.id).toEqual([...days].sort())
        for (const c of m.priceChanges ?? [])
          expect(c.input * c.output * c.cachedInput, m.id).toBeGreaterThan(0)
      }
    })

    it('marks explicitCache exactly on Anthropic (the others cache automatically)', () => {
      for (const m of rows) expect(m.explicitCache === true, m.id).toBe(provider === 'anthropic')
    })

    it('dates the unreported cache writes on exactly the Gemini 4 rows, which Google bills for them', () => {
      // Google bills cache writes on "all Gemini 4 models" from 2027-01-12 and its usage does not report
      // them; Anthropic and OpenAI report theirs, and the other Google rows have no write charge. A new
      // Gemini 4 row without the day would book its writes at the input price. Helium is one, though its id
      // drops the 4: Google's thinking guide counts `gemini-helium` among "Gemini 4 models".
      for (const m of rows) {
        const gemini4 = provider === 'google' && /^gemini-(4-|helium\b)/.test(m.id)
        expect(m.cacheWritesFrom, m.id).toBe(gemini4 ? '2027-01-12' : undefined)
      }
    })

    it('applies the long-prompt prices only above the threshold, to the whole request', () => {
      for (const m of rows.filter((r) => r.longPrompt)) {
        expect(priceFor(m, m.longPrompt!.above), m.id).toEqual(priceOn(m))
        expect(priceFor(m, m.longPrompt!.above + 1), m.id).toBe(m.longPrompt)
      }
    })

    it('prices a longer prompt higher, if it prices it apart at all', () => {
      for (const m of rows.filter((r) => r.longPrompt)) {
        const long = m.longPrompt!
        expect(long.above, m.id).toBeGreaterThan(0)
        expect(long.input, m.id).toBeGreaterThan(m.pricing!.input)
        expect(long.cachedInput, m.id).toBeGreaterThan(m.pricing!.cachedInput)
        expect(long.output, m.id).toBeGreaterThan(m.pricing!.output)
      }
    })
  }
)

describe('list prices by date', () => {
  // No catalogue row carries an announced change today; this is the shape the last one had.
  const row = {
    pricing: { input: 0.75, cachedInput: 0.075, output: 3.75 },
    priceChanges: [{ from: '2027-01-01', input: 1.5, cachedInput: 0.15, output: 7.5 }]
  }

  it('bills the price that applies on the day — the announced step included', () => {
    expect(priceOn(row, '2026-12-31')?.input).toBe(0.75)
    expect(priceOn(row, '2027-01-01')?.input).toBe(1.5)
    expect(priceOn(row, '2027-06-01')?.output).toBe(7.5)
  })

  it('is undefined for a row without hand-kept prices', () => {
    expect(priceOn({ pricing: undefined })).toBeUndefined()
  })

  it('counts an uncached token as written where the vendor bills the write and its usage gives no count', () => {
    // Google: from the row's day on, and only for a prompt it caches at all (4,096 tokens and up).
    const gemini4 = { provider: 'google' as const, cacheWritesFrom: '2027-01-12' }
    expect(unreportedWriteFactor(gemini4, 10_000, '2027-01-11')).toBe(1)
    expect(unreportedWriteFactor(gemini4, 10_000, '2027-01-12')).toBe(1.25)
    expect(unreportedWriteFactor(gemini4, 4_095, '2027-01-12')).toBe(1)
    expect(unreportedWriteFactor({ provider: 'google' }, 10_000, '2099-01-01')).toBe(1)
    // OpenAI: always, from 1,024 tokens; its usage counts the writes, so only a missing report needs this.
    expect(unreportedWriteFactor({ provider: 'openai' }, 1_024)).toBe(1.25)
    expect(unreportedWriteFactor({ provider: 'openai' }, 1_023)).toBe(1)
    expect(unreportedWriteFactor({ provider: 'mistral' }, 100_000)).toBe(1)
  })
})

describe('provider-aware model resolution', () => {
  it('keeps the historical single-provider behaviour by default', () => {
    expect(findModel('z-ai/glm-5.3').id).toBe('z-ai/glm-5.3')
    expect(findModel('does-not-exist').id).toBe(DEFAULT_MODEL_ID)
  })

  it('never lets an id cross to the wrong API — it degrades to the active provider’s default', () => {
    // A stored Sonnet-5 choice under the OpenAI provider is not an error, it is inactive there.
    expect(findModel('anthropic/claude-sonnet-5.6', 'openai').id).toBe(DEFAULT_OPENAI_MODEL_ID)
    expect(findModel('gpt-6.2-sol', 'openrouter').id).toBe(DEFAULT_MODEL_ID)
    expect(findModel('gpt-6.2-sol', 'openai').id).toBe('gpt-6.2-sol')
    // The same model under two ids: OpenRouter's prefixed row and Google's bare one never mix.
    expect(findModel('google/gemini-4-neon', 'google').id).toBe(DEFAULT_GOOGLE_MODEL_ID)
    expect(findModel('gemini-4-neon', 'openrouter').id).toBe(DEFAULT_MODEL_ID)
    expect(findModel('gemini-4-neon', 'google').id).toBe('gemini-4-neon')
    expect(findModel('anthropic/claude-sonnet-5.6', 'anthropic').id).toBe(DEFAULT_ANTHROPIC_MODEL_ID)
    expect(findModel('claude-opus-5-6', 'openrouter').id).toBe(DEFAULT_MODEL_ID)
    expect(findModel('claude-opus-5-6', 'anthropic').id).toBe('claude-opus-5-6')
    // Mistral hosts Z.ai's GLM under ids of its own; OpenRouter's GLM row is not one of them.
    expect(findModel('z-ai/glm-5.3', 'mistral').id).toBe(DEFAULT_MISTRAL_MODEL_ID)
    expect(findModel('zai-glm-5-4', 'mistral').id).toBe('zai-glm-5-4')
    expect(findModel('zai-glm-5-4', 'openrouter').id).toBe(DEFAULT_MODEL_ID)
    expect(findModel('mistral-large-4-0', 'google').id).toBe(DEFAULT_GOOGLE_MODEL_ID)
  })

  it('knows which ids must never travel to OpenRouter', () => {
    expect(isDirectOnlyId('gpt-6-luna')).toBe(true)
    expect(isDirectOnlyId('gemini-helium')).toBe(true)
    expect(isDirectOnlyId('google/gemini-helium')).toBe(false)
    expect(isDirectOnlyId('claude-haiku-5-5')).toBe(true)
    expect(isDirectOnlyId('anthropic/claude-haiku-5.5')).toBe(false)
    expect(isDirectOnlyId('some/unknown-model')).toBe(false)
    expect(isDirectOnlyId('zai-glm-5-3')).toBe(true)
    expect(isDirectOnlyId('deepseek-v4-1-flash-1017')).toBe(true)
    expect(isDirectOnlyId('z-ai/glm-5.3')).toBe(false)
  })

  it('answers membership the way Settings sanitizes stored choices', () => {
    expect(modelBelongsTo('gpt-6-luna', 'openai')).toBe(true)
    expect(modelBelongsTo('gpt-6-luna', 'openrouter')).toBe(false)
    expect(modelBelongsTo('anthropic/claude-sonnet-5.6', 'openrouter')).toBe(true)
    expect(modelBelongsTo('', 'openai')).toBe(false)
  })

  it('reviews with the strong model of each list, the one the settings page names as the default', () => {
    expect(
      (['openrouter', 'anthropic', 'google', 'mistral', 'openai'] as const).map(
        (p) => providerDefaults(p).review
      )
    ).toEqual(['z-ai/glm-5.3', 'claude-sonnet-5-6', 'gemini-4-neon', 'zai-glm-5-4', 'gpt-6.2-sol'])
    for (const p of ['openrouter', 'anthropic', 'google', 'mistral', 'openai'] as const)
      expect(providerDefaults(p).review).toBe(defaultReviewModelFor(p))
  })

  it('names only catalogue models in the per-provider defaults, chat defaults included', () => {
    for (const p of ['openrouter', 'anthropic', 'google', 'mistral', 'openai'] as const) {
      const d = providerDefaults(p)
      for (const id of [d.chat, d.research, d.review, d.writerFallback, d.match]) {
        expect(findModel(id, p).id, `${p}: ${id}`).toBe(id)
      }
      // The research default is a web search: a row the provider will not search with cannot be it.
      expect(findModel(d.research, p).webSearch, `${p}: ${d.research}`).not.toBe(false)
    }
  })

  it('marks the Mistral rows its web search refuses, and only those', () => {
    expect(
      AI_MODELS.filter((m) => m.webSearch === false)
        .map((m) => m.id)
        .sort()
    ).toEqual(['deepseek-v4-1-flash-1017', 'zai-glm-5-3-flash', 'zai-glm-5-4'])
  })
})

describe('the order the catalogue is shown in', () => {
  /**
   * One order serves the six pickers AND the cost table, and it is DERIVED (lab A→Z, strongest of
   * that lab first) rather than the order entries were written in. Held here because the whole
   * point is that a new entry sorts itself in: an edit that reintroduces hand-kept order would
   * otherwise pass everything else and only show up as a table that has quietly gone back to
   * scattering families.
   */
  it('groups by lab alphabetically, strongest first inside a lab', () => {
    const labs = AI_MODELS.map((m) => vendorOf(m.id))
    expect(labs, 'labs must be A→Z').toEqual([...labs].sort((a, b) => a.localeCompare(b)))
    // …and each lab must be one contiguous block, not two.
    expect(new Set(labs).size).toBe(labs.filter((l, i) => l !== labs[i - 1]).length)

    for (const lab of new Set(labs)) {
      const rated = AI_MODELS.filter((m) => vendorOf(m.id) === lab).map((m) => m.intelligence ?? -Infinity)
      expect(rated, `${lab} must run strongest first`).toEqual([...rated].sort((a, b) => b - a))
    }
  })

  it('closes a lab with its unrated rows instead of hiding them mid-block', () => {
    // Whisper is the case: rated nowhere on the language leaderboard, still listed for cost.
    const openai = AI_MODELS.filter((m) => vendorOf(m.id) === 'openai')
    expect(openai.at(-1)?.id).toBe('openai/whisper-large-v3')
  })
})

describe('reasoning effort per row', () => {
  const VOCAB = ['none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max']

  it('lists only known levels, in ascending order, and names a default or a floor only among them', () => {
    for (const m of AI_MODELS) {
      const levels = m.reasoningEfforts ?? []
      const ranks = levels.map((l) => VOCAB.indexOf(l))
      expect(
        ranks.every((r) => r >= 0),
        m.id
      ).toBe(true)
      expect(ranks, m.id).toEqual([...ranks].sort((a, b) => a - b))
      expect(new Set(levels).size, m.id).toBe(levels.length)
      if (m.defaultEffort) expect(levels, m.id).toContain(m.defaultEffort)
      if (m.researchEffort) expect(levels, m.id).toContain(m.researchEffort)
      if (m.minChatEffort) {
        expect(levels, m.id).toContain(m.minChatEffort)
        // A floor without its reason would cut the picker short with nothing to say why.
        expect(m.minChatEffortNote, m.id).toBeTruthy()
      }
    }
  })

  // OpenAI's model pages and reasoning guide, and OpenRouter's listing for the same models: 6.2 Sol and
  // 6.3 Astra take neither `none` nor `minimal`, Terra and Luna take `none` but not `minimal`, all four
  // take `max`; OpenAI documents medium as the default for Terra and Luna only. The two routes to one
  // model offer the same levels.
  it.each([
    ['gpt-6.2-sol', ['low', 'medium', 'high', 'xhigh', 'max'], undefined],
    ['gpt-6.1-terra', ['none', 'low', 'medium', 'high', 'xhigh', 'max'], 'medium'],
    ['gpt-6-luna', ['none', 'low', 'medium', 'high', 'xhigh', 'max'], 'medium'],
    ['gpt-6.3-astra', ['low', 'medium', 'high', 'xhigh', 'max'], undefined]
  ] as const)('%s offers the documented levels on both routes', (id, levels, dflt) => {
    const direct = findModel(id, 'openai')
    const routed = findModel(`openai/${id}`, 'openrouter')
    expect(direct.id).toBe(id)
    expect(routed.id).toBe(`openai/${id}`)
    expect(direct.reasoningEfforts).toEqual(levels)
    expect(routed.reasoningEfforts).toEqual(levels)
    expect(direct.defaultEffort).toBe(dflt)
  })

  // Anthropic's effort page and OpenRouter's listing: medium for every model but Fable. `max` is documented
  // and not offered on any of them.
  it.each([
    ['claude-sonnet-5-6', 'anthropic/claude-sonnet-5.6', 'medium'],
    ['claude-opus-5-6', 'anthropic/claude-opus-5.6', 'medium'],
    ['claude-fable-5-2', 'anthropic/claude-fable-5.2', 'high'],
    ['claude-haiku-5-5', 'anthropic/claude-haiku-5.5', 'medium']
  ] as const)('%s offers one set of levels on both routes and names its default', (id, or, dflt) => {
    const direct = findModel(id, 'anthropic')
    const routed = findModel(or, 'openrouter')
    expect([direct.id, routed.id]).toEqual([id, or])
    expect(direct.reasoningEfforts).toEqual(['low', 'medium', 'high', 'xhigh'])
    expect(routed.reasoningEfforts).toEqual(direct.reasoningEfforts)
    expect([direct.defaultEffort, routed.defaultEffort]).toEqual([dflt, dflt])
    expect(routed.intelligence).toBe(direct.intelligence)
  })

  // Every level of the vocabulary sent to every Mistral row on 2026-12-03: these are the ones it took.
  it.each([
    ['mistral-large-4-0', ['low', 'medium', 'high'], 'high'],
    ['zai-glm-5-3', ['low', 'high', 'max'], undefined],
    ['zai-glm-5-3-flash', ['low', 'high', 'max'], undefined],
    ['deepseek-v4-1-flash-1017', ['none', 'low', 'high', 'xhigh', 'max'], 'none']
  ] as const)('%s offers the levels Mistral took for it', (id, levels, dflt) => {
    const row = findModel(id, 'mistral')
    expect(row.id).toBe(id)
    expect(row.reasoningEfforts).toEqual(levels)
    expect(row.defaultEffort).toBe(dflt)
  })

  // Measured on the direct Anthropic route only; every other row's legs keep the default, low.
  it('raises the research effort on the direct Claude Sonnet and Haiku rows alone', () => {
    expect(
      AI_MODELS.filter((m) => m.researchEffort)
        .map((m) => `${m.id}:${m.researchEffort}`)
        .sort()
    ).toEqual(['claude-haiku-5-5:high', 'claude-sonnet-5-6:high'])
  })

  it('puts the chat floor on GPT-6 Luna alone, on both routes, and leaves it the cheap roles', () => {
    expect(
      AI_MODELS.filter((m) => m.minChatEffort)
        .map((m) => m.id)
        .sort()
    ).toEqual(['gpt-6-luna', 'openai/gpt-6-luna'])
    expect(findModel('gpt-6-luna', 'openai').minChatEffort).toBe('high')
    expect(findModel('openai/gpt-6-luna', 'openrouter').minChatEffort).toBe('high')
    // The floor is the chat's: Luna stays the default for research, writer fallback and matching.
    const { research, writerFallback, match } = providerDefaults('openai')
    expect([research, writerFallback, match]).toEqual(Array(3).fill('gpt-6-luna'))
    expect(providerDefaults('openrouter').match).toBe('openai/gpt-6-luna')
  })
})

describe('the pace word in a descriptor', () => {
  // A strength or price word follows a figure that covers every row; "slow" follows our own runs, and
  // a row nobody has timed must not carry it, however slow it feels (measuredPace.ts).
  it('says "slow" exactly where our own measurements earn it, and says it last', () => {
    for (const m of AI_MODELS.filter((r) => !r.userAdded)) {
      const slow = isSlow(RUN_TIMES[m.id])
      expect(/\bslow\b/.test(m.descriptor), `${m.id}: "${m.descriptor}"`).toBe(slow)
      if (slow) expect(m.descriptor, m.id).toMatch(/[,·] slow$/)
    }
  })

  it('rests every measurement on a catalogue row, a default chat model and enough paired studies', () => {
    const defaultChats = (['openrouter', 'anthropic', 'google', 'mistral', 'openai'] as const).map(
      (p) => providerDefaults(p).chat
    )
    for (const [id, t] of Object.entries(RUN_TIMES)) {
      expect(AI_MODELS.map((m) => m.id)).toContain(id)
      // A default that has since retired still stands for the runs made against it.
      expect(defaultChats, id).toContain(RETIRED_MODELS[t.reference] ?? t.reference)
      expect(t.studies.length, id).toBeGreaterThanOrEqual(MIN_STUDIES)
      expect(t.minutes, id).toHaveLength(t.studies.length)
      expect(t.referenceMinutes, id).toHaveLength(t.studies.length)
      expect(Math.min(...t.minutes, ...t.referenceMinutes), id).toBeGreaterThan(0)
      expect(t.measured, id).toMatch(/^\d{4}-\d{2}-\d{2}$/)
    }
  })

  it('compares medians and needs more than the factor, not the factor itself', () => {
    const base = { measured: '2026-11-15', effort: 'high', studies: ['a', 'b', 'c'], reference: 'x' } as const
    const run = (minutes: number[], referenceMinutes: number[]): RunTimeMeasurement => ({
      ...base,
      studies: [...base.studies],
      minutes,
      referenceMinutes
    })
    // One outlier on either side moves neither median.
    expect(slowdown(run([60, 20, 21], [7, 7, 30]))).toBe(3)
    expect(isSlow(run([60, 20, 21], [7, 7, 30]))).toBe(false)
    expect(isSlow(run([60, 22, 21], [7, 7, 30]))).toBe(true)
    expect(slowdown(run([10, 40], [3, 5]))).toBe(6.25)
    expect(isSlow(undefined)).toBe(false)
  })
})
