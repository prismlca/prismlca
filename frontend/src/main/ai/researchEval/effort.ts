/**
 * The research legs' reasoning effort as a variant of the research eval (`PRISM_EVAL_EFFORT`). It sets the catalogue
 * row's `researchEffort` for every model the run uses — the one field the legs read their effort from (`legEffort` in
 * subagent.ts) — so a run measures exactly what the app would do with that value in the row. Unset, every row keeps
 * its own.
 */
import { REASONING_EFFORTS, type ReasoningEffort } from '../../../shared/aiDefaults'

type Models = typeof import('../models')

/** The effort the switch names, checked against the efforts the app knows; undefined when it is unset. */
export function evalEffort(raw: string | undefined): ReasoningEffort | undefined {
  const v = raw?.trim()
  if (!v) return undefined
  if (!(REASONING_EFFORTS as readonly string[]).includes(v))
    throw new Error(`PRISM_EVAL_EFFORT: "${v}" is none of ${REASONING_EFFORTS.join(', ')}`)
  return v as ReasoningEffort
}

/** The models module with every row's `researchEffort` set to `effort`; the module itself when there is none. */
export function withResearchEffort(m: Models, effort: ReasoningEffort | undefined): Models {
  if (!effort) return m
  const findModel: Models['findModel'] = (...a) => ({ ...m.findModel(...a), researchEffort: effort })
  return { ...m, findModel }
}

/**
 * The effort a run measures: the switch's, refused when the legs of `model` would not run at it — a model without a
 * catalogue row under the active provider keeps `low` whatever the switch says (`legEffort`), and a report must not
 * name an effort its requests never used.
 */
export function effortFor(
  model: string,
  raw: string | undefined,
  legEffort: (model: string) => ReasoningEffort
): ReasoningEffort | undefined {
  const effort = evalEffort(raw)
  if (effort && legEffort(model) !== effort)
    throw new Error(
      `PRISM_EVAL_EFFORT=${effort} does not reach ${model}: its legs run at ${legEffort(model)} ` +
        '(no catalogue row under the active provider)'
    )
  return effort
}
