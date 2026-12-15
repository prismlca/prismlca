/**
 * What the reviewer of a batch-built model is told about the run it belongs to: the settings a person
 * made once for every product, which the model's builder had to follow and cannot change.
 *
 * Without it the reviewer reads the profile's sentences as this model's own choices. A goal that
 * promises more than the delivered data can carry, an indicator that leaves something out, a boundary
 * that is a poor fit: each was raised again in nearly every model of a run, often as the gravest
 * finding, and the builder could answer none of them. The list is the profile itself and the run's own
 * rules, never a hand-kept catalogue of "known" objections: what counts as given is whatever the
 * person set.
 *
 * The reviewer still judges freely whether the model FOLLOWS the settings. What it doubts about a setting
 * it says in one finding of the lowest group, so the doubt keeps its place on record — the builder's one
 * answer, the report's limitations, the review page — without counting several times or as the gravest.
 * The place to act on it is the profile.
 *
 * Text a model reads, so English, and tested on a model before it changed — with the case where the
 * model breaks a setting, which must stay a finding.
 */
import { allowedSources } from './briefing'
import type { Briefing, Profile } from './runRecords'

const GATE_BOUNDARIES = new Set(['cradle-to-gate', 'gate-to-gate'])

const methodsLine = (p: Profile): string => {
  const methods = (p.methods ?? []).map((m) => m.join(' › '))
  if (methods.length) return methods.join('; ')
  return p.method_family ? `every indicator of ${p.method_family}` : ''
}

/** The profile's settings and the portfolio's own rules as lines for the reviewer; a setting nobody made
 *  is left out. */
export function settingLines(p: Profile, rules: Briefing['rules']['rules'] = []): string[] {
  const fu = p.functional_unit ?? {}
  const td = p.transport_defaults ?? {}
  const sources = allowedSources(p)
  const own = rules
    .map((r, i) =>
      typeof r === 'string'
        ? { id: `${i + 1}`, text: r.trim() }
        : { id: r.id ?? `${i + 1}`, text: (r.text ?? '').trim() }
    )
    .filter((r) => r.text)
  const lines: Array<[string, string]> = [
    [
      'Goal of the study, word for word the same in every model of the run',
      p.purpose ? `“${p.purpose}”` : ''
    ],
    [
      'Functional unit',
      [fu.primary, fu.secondary ? `also reported ${fu.secondary}` : ''].filter(Boolean).join('; ')
    ],
    ['System boundary', p.boundary ?? ''],
    ['Life-cycle stages', (p.stages ?? []).join(', ')],
    ['Background database', p.background?.database ?? ''],
    ['Impact methods', methodsLine(p)],
    ['Electricity', p.electricity ?? ''],
    ['Country of sale, recorded as the study’s geography', p.country_of_sale ?? ''],
    [
      'Sources the builder may use, and no other',
      `${sources.join(', ')}${sources.includes('web research') || p.web_research ? '' : ' (no web research)'}`
    ],
    [
      'Distribution',
      GATE_BOUNDARIES.has(p.boundary ?? '')
        ? `outside the system boundary (${p.boundary}), so not to be modelled`
        : td.distribution_km != null || td.mode
          ? `${td.distribution_km ?? '?'} km by ${td.mode || '(mode not set)'}, where the product's data says nothing`
          : ''
    ],
    ...own.map((r): [string, string] => [`Fixed rule ${r.id}`, r.text])
  ]
  return lines.filter(([, v]) => v.trim()).map(([k, v]) => `- ${k}: ${v}`)
}

/** The dossier's section about the run. */
export function reviewFrame(p: Profile, rules: Briefing['rules']['rules'] = []): string {
  const lines = settingLines(p, rules)
  return [
    'SET BY THE RUN, NOT BY THIS MODEL: this model is one of many that one batch run builds under the same ' +
      'settings. A person made them once, for every product; whoever built this model had to follow them ' +
      'and cannot change them:',
    ...lines,
    'A doubt about one of these settings ITSELF — the goal promises more than such data can carry, a method ' +
      "leaves something out, the boundary or a default is a poor choice — is not this model's fault: it " +
      'would stand in every model of the run, and nobody working on this one can act on it. Do not raise ' +
      'such doubts one by one, and never under "Blocking" or "Should fix": collect all of them in ONE ' +
      'finding under "Worth a look", written as a single line that begins "Run settings:" and names each ' +
      'doubt in a few words, separated by semicolons — the place to argue them is the profile, not this ' +
      'model. Without such a doubt, write no such finding.',
    'Whether this model FOLLOWS the settings is yours to judge like everything else. A model that departs ' +
      'from one — another functional unit, a stage outside the boundary, a source that is not allowed, a ' +
      'default used although the product has the value, a text that claims more than the goal above — is a ' +
      'finding of its own, in the group it deserves. So is every error in what the builder did within them.'
  ].join('\n')
}
