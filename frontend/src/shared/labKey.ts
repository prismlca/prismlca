/**
 * The AI-lab key for a model id — the one rule, shared, because two places must agree on it: the
 * settings table draws a logo from it (renderer) and the catalogue is ORDERED by it (main). Two
 * copies of this line would eventually disagree, and the symptom would be a table whose logo column
 * stops reading as blocks for exactly one vendor.
 *
 * OpenRouter ids carry their vendor as the prefix before the "/"; a BARE id (no slash) belongs to one
 * of the vendors PrismLCA talks to directly — none of their APIs uses vendor prefixes. Anthropic's ids
 * start with `claude-`, Google's with their family name (`gemini-…`, `gemma-…`), Mistral's with its
 * families (`mistral-…`, `voxtral-…`, …) or with the lab of a model it hosts (`zai-glm-…`, `deepseek-…`);
 * everything else bare is OpenAI's. The lab is the model's maker, so GLM served by Mistral shows Z.ai's
 * logo — the provider that bills it is `billedBy`'s answer.
 */
export function labKey(modelId: string): string {
  if (modelId.includes('/')) return modelId.split('/')[0]
  return bareLab(modelId)
}

/** Mistral's own model families, as its API ids begin. */
const MISTRAL_FAMILY = /^(mistral|magistral|ministral|codestral|devstral|pixtral|voxtral)-/

/** The direct vendor of a bare id: who serves and bills it. */
const bareVendor = (id: string): 'anthropic' | 'google' | 'mistral' | 'openai' =>
  /^claude-/.test(id)
    ? 'anthropic'
    : /^(gemini|gemma)-/.test(id)
      ? 'google'
      : MISTRAL_FAMILY.test(id) || /^(zai-glm|deepseek)-/.test(id)
        ? 'mistral'
        : 'openai'

/** The lab that made a bare id's model. The keys match OpenRouter's prefixes, so one logo serves both
 *  routes: Mistral's own models are `mistralai`, the ones it hosts keep their maker's key. */
const bareLab = (id: string): string => {
  if (/^zai-glm-/.test(id)) return 'z-ai'
  if (/^deepseek-/.test(id)) return 'deepseek'
  const vendor = bareVendor(id)
  return vendor === 'mistral' ? 'mistralai' : vendor
}

/**
 * Which provider BILLED a ledger row, from its model id alone — the ledger keys rows by id and was
 * never given a provider column. A vendor prefix means OpenRouter (`openai/whisper-large-v3` included,
 * `google/gemini-4-hydrogen` too); a bare id is the direct vendor that serves it — for Anthropic, Google
 * and OpenAI the lab `labKey` names, for the models Mistral hosts Mistral rather than their maker.
 */
export function billedBy(modelId: string): 'openrouter' | 'anthropic' | 'google' | 'mistral' | 'openai' {
  if (modelId.includes('/')) return 'openrouter'
  return bareVendor(modelId)
}
