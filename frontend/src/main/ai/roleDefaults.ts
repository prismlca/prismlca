/**
 * The default model for each job the app gives a model — chat, research, review, the report writer's
 * fallback and the import matcher — under each provider. One table, because the sub-agents, the writer,
 * the importer and the settings page must name the same model for a role: an empty setting means
 * "this row", and a row that named a model another provider cannot reach is a run that fails over a
 * default nobody chose. Whenever the catalogue changes, every row here is decided again.
 */
import {
  DEFAULT_ANTHROPIC_MODEL_ID,
  DEFAULT_GOOGLE_MODEL_ID,
  DEFAULT_MISTRAL_MODEL_ID,
  DEFAULT_MODEL_ID,
  DEFAULT_OPENAI_MODEL_ID,
  defaultReviewModelFor,
  type AiProviderId
} from '../../shared/aiDefaults'

/**
 * The default model per JOB, per provider. On OpenRouter these are the ids that have carried the
 * sub-agents since GLM 5.3 replaced 5.2 (research/review) and the writer's cheap fallback; under
 * OpenAI the cheap tier (Luna) takes over the cheap roles — same "inexpensive, solid synthesis"
 * reasoning, one family. The reviewer is no cheap role: it comes from defaultReviewModelFor, which the
 * settings page reads too. The exported constants at the historic sites (RESEARCH_MODEL,
 * REVIEW_MODEL, FALLBACK_MODEL) are assigned FROM here, so the two can never drift. The context
 * summariser has no role here: it runs on the chat model (compactionSummary.ts, summariseDropped).
 */
export function providerDefaults(p: AiProviderId): {
  chat: string
  research: string
  review: string
  writerFallback: string
  /** The import matcher. GPT-6 Luna on both routes, measured on four real
   *  import sets against GLM 5.3 Flash: 219 flows in 123 s instead of 20 min and
   *  $0.03 instead of $0.23 at 173 against 177 placed; on the material inputs GLM returned "no usable
   *  answer" 58 times, Luna none; Creosol and AOX, which GLM booked wrongly, Luna left open. */
  match: string
} {
  if (p === 'openai')
    return {
      chat: DEFAULT_OPENAI_MODEL_ID,
      research: 'gpt-6-luna',
      review: defaultReviewModelFor('openai'),
      writerFallback: 'gpt-6-luna',
      match: 'gpt-6-luna'
    }
  // Under Google the cheap roles run on the chat default, Gemini Helium: the cheapest Google row, the
  // only one a free-tier key reaches, and the model Google's docs name for new projects. It took these
  // roles over from Gemini 4 Hydrogen, its predecessor at the same price. Unmeasured as matcher (the
  // OpenRouter/OpenAI choice was measured on four import sets); the first paid run says. Under
  // Anthropic the cheap roles go to Haiku 5.5, as they go to Luna under OpenAI: the cheapest class, and
  // Anthropic's strongest model at that price. Unmeasured as matcher. The reviewer is not a cheap role on
  // any of them (defaultReviewModelFor).
  if (p === 'anthropic')
    return {
      chat: DEFAULT_ANTHROPIC_MODEL_ID,
      research: 'claude-haiku-5-5',
      review: defaultReviewModelFor('anthropic'),
      writerFallback: 'claude-haiku-5-5',
      match: 'claude-haiku-5-5'
    }
  if (p === 'google')
    return {
      chat: DEFAULT_GOOGLE_MODEL_ID,
      research: 'gemini-helium',
      review: defaultReviewModelFor('google'),
      writerFallback: 'gemini-helium',
      match: 'gemini-helium'
    }
  // Under Mistral, research needs one of the two models its web search takes (Large 4 and GLM 5.3; the
  // others answer "does not support builtin connectors", measured 2026-12-03). Large 4 is the cheaper one
  // at half GLM 5.3's token price, and it keeps the researcher a different model than the reviewer. The
  // writer's fallback and the matcher go to GLM 5.3 Flash, the cheapest row — not DeepSeek, which is a
  // preview Mistral may train on. Unmeasured as matcher, like Google's and Anthropic's choice.
  if (p === 'mistral')
    return {
      chat: DEFAULT_MISTRAL_MODEL_ID,
      research: 'mistral-large-4-0',
      review: defaultReviewModelFor('mistral'),
      writerFallback: 'zai-glm-5-3-flash',
      match: 'zai-glm-5-3-flash'
    }
  return {
    chat: DEFAULT_MODEL_ID,
    // Research on the Flash sibling: same lab and price class, chosen on its agentic score under
    // v4.3, 1M context — and the review on the NON-flash sibling, so the reviewer is at least a
    // different model than the researcher.
    research: 'z-ai/glm-5.3-flash',
    review: defaultReviewModelFor('openrouter'),
    writerFallback: 'deepseek/deepseek-v4.1-flash-1017',
    match: 'openai/gpt-6-luna'
  }
}
