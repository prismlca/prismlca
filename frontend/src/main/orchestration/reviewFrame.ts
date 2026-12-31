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
 * Each setting carries a tag ([S1] …) and each doubt starts with the tag of the setting it doubts, so the
 * release of a run's pilots can show the doubts per setting (orchestration/setting_doubts.py on the backend) without a second
 * request and without sorting them by words. What each tag meant is recorded with the review: the numbers
 * follow the settings a profile has, which differ between runs.
 *
 * Text a model reads, so English, and tested on a model before it changed — with the case where the
 * model breaks a setting, which must stay a finding.
 */
import { asSold } from './asSold'
import { allowedSources } from './briefing'
import type { Briefing, Profile } from './runRecords'

const GATE_BOUNDARIES = new Set(['cradle-to-gate', 'gate-to-gate'])

const methodsLine = (p: Profile): string => {
  const methods = (p.methods ?? []).map((m) => m.join(' › '))
  if (methods.length) return methods.join('; ')
  return p.method_family ? `every indicator of ${p.method_family}` : ''
}

/** One setting as the reviewer reads it: its tag, a short name for the page, and its line. */
export interface FrameSetting {
  tag: string
  name: string
  line: string
}

/** The profile's settings and the portfolio's own rules, tagged in order; a setting nobody made is left
 *  out. */
export function frameSettings(p: Profile, rules: Briefing['rules']['rules'] = []): FrameSetting[] {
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
  // [name on the page, the words the reviewer reads, the setting]
  const settings: Array<[string, string, string]> = [
    [
      'Goal',
      'Goal of the study, word for word the same in every model of the run',
      p.purpose ? `“${p.purpose}”` : ''
    ],
    [
      'Functional unit',
      'Functional unit',
      [fu.primary, fu.secondary ? `also reported ${fu.secondary}` : '', asSold(fu.primary)]
        .filter(Boolean)
        .join('; ')
    ],
    ['System boundary', 'System boundary', p.boundary ?? ''],
    ['Life-cycle stages', 'Life-cycle stages', (p.stages ?? []).join(', ')],
    ['Background database', 'Background database', p.background?.database ?? ''],
    ['Impact methods', 'Impact methods', methodsLine(p)],
    ['Electricity', 'Electricity', p.electricity ?? ''],
    ['Country of sale', 'Country of sale, recorded as the study’s geography', p.country_of_sale ?? ''],
    [
      'Allowed sources',
      'Sources the builder may use, and no other',
      `${sources.join(', ')}${sources.includes('web research') || p.web_research ? '' : ' (no web research)'}`
    ],
    [
      'Distribution',
      'Distribution',
      GATE_BOUNDARIES.has(p.boundary ?? '')
        ? `outside the system boundary (${p.boundary}), so not to be modelled`
        : td.distribution_km != null || td.mode
          ? `${td.distribution_km ?? '?'} km by ${td.mode || '(mode not set)'}, where the product's data says nothing`
          : ''
    ],
    ...own.map((r): [string, string, string] => [`Fixed rule ${r.id}`, `Fixed rule ${r.id}`, r.text])
  ]
  return settings
    .filter(([, , v]) => v.trim())
    .map(([name, words, v], i) => ({ tag: `S${i + 1}`, name, line: `- [S${i + 1}] ${words}: ${v}` }))
}

/** The builder had a photo of the product and the reviewer has none: without this, a pack read off it looks invented. */
const PHOTO =
  "The builder also had the product's photo, which you do not see. The form of the pack taken from it (source " +
  '"product photo") is delivered data: do not call it unsourced or ask for proof. A photo shows no mass, no ' +
  'exact material and nothing inside a closed pack: one of these given with the photo as its only source is a finding.'

/** The dossier's section about the run, and the short name of each setting by its tag — recorded with the
 *  review, so what a tag meant stays readable after the profile has changed. */
export function reviewFrame(
  p: Profile,
  rules: Briefing['rules']['rules'] = [],
  photo = false
): { text: string; tags: Record<string, string> } {
  const settings = frameSettings(p, rules)
  const text = [
    'SET BY THE RUN, NOT BY THIS MODEL: this model is one of many that one batch run builds under the same ' +
      'settings. A person made them once, for every product; whoever built this model had to follow them ' +
      'and cannot change them:',
    ...settings.map((s) => s.line),
    'A doubt about one of these settings ITSELF — the goal promises more than such data can carry, a method ' +
      "leaves something out, the boundary or a default is a poor choice — is not this model's fault: it " +
      'would stand in every model of the run, and nobody working on this one can act on it. Do not raise ' +
      'such doubts one by one, and never under "Blocking" or "Should fix": collect all of them in ONE ' +
      'finding under "Worth a look", written as a single line that begins "Run settings:" and names each ' +
      'doubt in a few words, each doubt starting with the tag of the setting it doubts ("[S3] …"), ' +
      'separated by semicolons — the place to argue them is the profile, not this model. Without such a ' +
      'doubt, write no such finding.',
    'Whether this model FOLLOWS the settings is yours to judge like everything else. A model that departs ' +
      'from one — another functional unit, a stage outside the boundary, a source that is not allowed, a ' +
      'default used although the product has the value, a text that claims more than the goal above — is a ' +
      'finding of its own, in the group it deserves. So is every error in what the builder did within them.',
    ...(photo ? [PHOTO] : [])
  ].join('\n')
  return { text, tags: Object.fromEntries(settings.map((s) => [s.tag, s.name])) }
}
